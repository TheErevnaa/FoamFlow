#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""OpenFOAM 13 Lagrangian cloud dictionaries.

The v13 cloud framework replaces the pre-v13 `constant/<name>Properties` blob
with five kinds of file:

    0/Lagrangian/<cloud>/{U,d,number,rho}        per-parcel initial fields
    constant/Lagrangian/<cloud>/LagrangianModels     injection + force models
    constant/Lagrangian/<cloud>/physicalProperties   kinematic clouds only
    system/Lagrangian/<cloud>/LagrangianSchemes      tracking + discretisation
    system/Lagrangian/<cloud>/LagrangianSolution     sub-cycling controls

None of this tree does anything on its own -- see `activation.py`. A cloud
exists only because an entry in `constant/fvModels` (two-way) or in the
controlDict `functions` (one-way) constructs it, and the KEYWORD of that entry
is the cloud name that names these directories.

Two contracts are load-bearing and were verified against /opt/openfoam13/src:

* `LagrangianSchemes` and `LagrangianSolution` are `MUST_READ_IF_MODIFIED`
  (`LagrangianSchemes.C:244`, `LagrangianSolution.C:48`), so once a cloud
  exists a missing file is a FatalIOError, not a defaulted run. All five
  `*Schemes` sub-dicts are individually mandatory (`subDict`, :62) but an empty
  `{}` body is legal -- which is what the tutorials write for
  `averagingSchemes`.
* `LagrangianModels` is the opposite: it downgrades MUST_READ to NO_READ when
  absent (`LagrangianModels.C:37-55`), so a cloud with no models constructs
  cleanly, never injects, and stays empty for the whole run.
"""
import logging; from foamflow.openfoam.generation_report import writer_fault
import re
from pathlib import Path

from PyFoam.Basics.DataStructures import Unparsed

from foamflow.openfoam.file_system import FileSystem
from foamflow_core.openfoam.dictionary.dictionary_file import DataClass, DictionaryFile

logger = logging.getLogger(__name__)


# Rule A -- the cloud type fixes both the 0/ field set and whether a cloud
# `physicalProperties` may exist. Every field listed is MUST_READ, so a missing
# one is fatal; `rhoByRhoc` is a positional dimensionedScalar with no default
# (`coupledToIncompressibleFluid.C:98-100`), so for the kinematic clouds the
# file is required and for the others it must NOT be written at all.
CLOUD_TYPES = {
    'kinematicParticleCloud': {'fields': ('U', 'd'), 'rhoByRhoc': True},
    'kinematicParcelCloud': {'fields': ('U', 'd', 'number'), 'rhoByRhoc': True},
    'particleCloud': {'fields': ('U', 'd', 'rho'), 'rhoByRhoc': False},
    'parcelCloud': {'fields': ('U', 'd', 'number', 'rho'), 'rhoByRhoc': False},
}

# Per-field header data. The `class` is checked by the solver on read, so a
# mesh-field class here is rejected outright.
_FIELD_SPEC = {
    'U': (DataClass.CLASS_LAGRANGIAN_VECTOR_FIELD, '[velocity]'),
    'd': (DataClass.CLASS_LAGRANGIAN_SCALAR_FIELD, '[length]'),
    'number': (DataClass.CLASS_LAGRANGIAN_SCALAR_FIELD, '[]'),
    'rho': (DataClass.CLASS_LAGRANGIAN_SCALAR_FIELD, '[density]'),
}

# Force models that add an `Sp(<coeff>,U)` semi-implicit coupling term, and the
# coefficient symbol each contributes (Rule B).
_SP_COEFF_BY_MODEL = {
    'SchillerNaumannDrag': 'D',
    'GidaspowErgunWenYuDrag': 'D',
    'SaffmanMeiLift': 'L',
}


def v13_cloud_type_name(cloud_type: str) -> str:
    """The `type` entry of a v13 cloud: OpenFOAM 13 builds it as <type>Cloud, so a legacy parcel name left on a
    cloud of this framework falls back to the type its fields and files are already written for."""
    return cloud_type if cloud_type in CLOUD_TYPES else 'parcelCloud'


def required_fields_for(cloud_type: str) -> tuple:
    """The 0/Lagrangian/<cloud>/ field names this cloud type MUST carry."""
    return CLOUD_TYPES.get(cloud_type, CLOUD_TYPES['parcelCloud'])['fields']


def cloud_needs_rho_by_rhoc(cloud_type: str) -> bool:
    """True when this cloud type requires a `physicalProperties` rhoByRhoc."""
    return CLOUD_TYPES.get(cloud_type, CLOUD_TYPES['parcelCloud'])['rhoByRhoc']


def _num(value, default=None):
    """A dictionary value that may already carry a unit suffix.

    `2.5 [um]` and `[velocity]` are OpenFOAM syntax, not strings: PyFoam would
    quote them. Anything with a bracket or a space goes through Unparsed;
    a plain number is left alone so it formats normally.
    """
    if value is None:
        return default
    text = str(value).strip()
    if not text:
        return default
    return Unparsed(text) if ('[' in text or ' ' in text) else text


def _coeffs(values: dict) -> dict:
    """Coefficients, preserving nesting.

    A source coefficient may itself be a sub-dictionary -- every
    distribution-driven field writes `distribution { type RosinRammler; ... }`.
    """
    out = {}
    for key, value in (values or {}).items():
        out[key] = _coeffs(value) if isinstance(value, dict) else _num(value)
    return out


def _entry_block(entry: dict) -> dict:
    """{'type': ..., **coeffs} for one boundary or source entry."""
    block = {'type': entry.get('type', 'calculated')}
    block.update(_coeffs(entry.get('coeffs')))
    return block


class LagrangianField(DictionaryFile):
    """0/Lagrangian/<cloud>/<field>.

    Carries three blocks the mesh-field writers have no analogue for:
    a `boundaryField` of PATCH-INTERACTION types (escapeVelocity /
    reboundVelocity / stickVelocity / calculated -- not flow BCs), and a
    `sources` trailer giving the value a parcel takes when each named
    LagrangianModel creates it.

    The `sources` keys MUST match the LagrangianModels sub-dict keywords
    exactly (`CloudStateField.C:85` indexes `sources()[model.name()]`), so
    renaming a model without renaming it here breaks every field at once.
    """

    def __init__(self, rname, cloud, fieldName, time='0'):
        dataClass, dimensions = _FIELD_SPEC.get(
            fieldName, (DataClass.CLASS_LAGRANGIAN_SCALAR_FIELD, '[]'))
        # POSIX separators: the header `location` is written verbatim, and on
        # Windows str(Path) yields backslashes, which is not OpenFOAM syntax.
        location = (Path(str(time)) / rname / 'Lagrangian' / cloud.name).as_posix()
        super().__init__(FileSystem.caseRoot(), location, fieldName, dataClass)
        self._cloud = cloud
        self._fieldName = fieldName
        self._dimensions = dimensions

    def build(self):
        if self._data is not None:
            return self

        fieldData = next((f for f in (self._cloud.fields or [])
                          if f.name == self._fieldName), None)

        initial = None
        if fieldData is not None and fieldData.initial_value:
            initial = _num(fieldData.initial_value)
            # FA-A40-9: the uniform value must match the field class; a
            # LagrangianVectorField needs a vector, a scalar field a scalar.
            text = str(fieldData.initial_value).strip()
            isVector = bool(re.fullmatch(r'\(\s*\S+\s+\S+\s+\S+\s*\)', text))
            wantVector = (_FIELD_SPEC.get(self._fieldName, (None,))[0]
                          == DataClass.CLASS_LAGRANGIAN_VECTOR_FIELD)
            if isVector != wantVector or (not wantVector and '(' in text):
                initial = None
        if initial is None:
            initial = Unparsed('(0 0 0)') if self._fieldName == 'U' else '0'

        boundary = {
            # Constraint patches (empty/wedge/cyclic/...) must carry their own
            # patchField in a cloud field exactly as in a mesh field; the stock
            # include is how every tutorial supplies them.
            '#includeEtc': '"caseDicts/setConstraintTypes"',
        }
        entries = list(fieldData.boundary_entries) if fieldData is not None else []
        if not entries:
            # A cloud field with no patch entries is unreadable: the solver
            # needs a condition for every patch. `calculated` on a catch-all is
            # the inert default both tutorials use for the scalar fields.
            entries = [{'patch': '".*"', 'type': 'calculated', 'coeffs': {}}]
        for entry in entries:
            patch = str(entry.get('patch', '')).strip()
            if not patch:
                continue
            boundary[patch] = _entry_block(entry)

        self._data = {
            'dimensions': Unparsed(self._dimensions),
            'internalField': ('uniform', initial),
            'boundaryField': boundary,
        }

        sources = {}
        for entry in (fieldData.source_entries if fieldData is not None else []):
            model = str(entry.get('model', '')).strip()
            if not model:
                continue
            sources[model] = _entry_block(entry)
        if sources:
            self._data['sources'] = sources

        return self


class LagrangianModelsDict(DictionaryFile):
    """constant/Lagrangian/<cloud>/LagrangianModels.

    `{name: {'type': <RTS type>, **coeffs}}`. The name is free -- it is what the
    per-field `sources` blocks key off -- while the type must be one of the 12
    registered LagrangianModel types.
    """

    def __init__(self, rname, cloud):
        super().__init__(FileSystem.caseRoot(),
                         self.constantLocation(Path(rname) / 'Lagrangian' / cloud.name).as_posix(),
                         'LagrangianModels')
        self._cloud = cloud

    def build(self):
        if self._data is not None:
            return self
        data = {}
        for name, spec in (self._cloud.lagrangian_models or {}).items():
            if not isinstance(spec, dict) or not spec.get('type'):
                continue
            block = {'type': spec['type']}
            for key, value in spec.items():
                if key != 'type':
                    block[key] = _num(value)
            data[name] = block
        # Absent is legal and silent (LagrangianModels.C:37-55): the cloud
        # constructs, never injects, and stays empty. Warn rather than emit an
        # empty dictionary that reads as deliberate.
        if not data:
            logger.warning(
                "Cloud '%s' has no Lagrangian models; it will construct but "
                "never inject a parcel.", self._cloud.name)
            self._data = None
            return self
        self._data = data
        return self


class LagrangianPhysicalProperties(DictionaryFile):
    """constant/Lagrangian/<cloud>/physicalProperties -- kinematic clouds only.

    A kinematic cloud has no parcel mass of its own, so it needs the density
    ratio `rhoByRhoc` to convert carrier forces into accelerations. A massive
    cloud (`particleCloud` / `parcelCloud`) carries a real `rho` field instead
    and this file must NOT exist -- stackPlume ships no such file, and a writer
    that always emits one changes that case's physics.
    """

    def __init__(self, rname, cloud):
        super().__init__(FileSystem.caseRoot(),
                         self.constantLocation(Path(rname) / 'Lagrangian' / cloud.name).as_posix(),
                         'physicalProperties')
        self._cloud = cloud

    def build(self):
        if self._data is not None:
            return self
        if not cloud_needs_rho_by_rhoc(self._cloud.cloud_type):
            # `_write` unlinks the path for empty data, so a case that switches
            # from a kinematic to a massive cloud drops the stale file.
            self._data = None
            return self
        props = self._cloud.physical_properties or {}
        value = props.get('rhoByRhoc')
        if value is None:
            logger.warning(
                "Cloud '%s' is a %s but has no rhoByRhoc; the solver will "
                "abort reading constant/Lagrangian/%s/physicalProperties.",
                self._cloud.name, self._cloud.cloud_type, self._cloud.name)
            self._data = None
            return self
        self._data = {'rhoByRhoc': _num(value)}
        return self


class LagrangianSchemesDict(DictionaryFile):
    """system/Lagrangian/<cloud>/LagrangianSchemes -- derived, not stored.

    Every entry is fixed boilerplate except two deltas driven by the cloud's own
    configuration (Rule B), so the GUI asks for `tracking` and `ddt` and derives
    the rest. Storing the dictionary instead would mean round-tripping keys like
    `Sp(D,U)` and `".*"` through the CoreDB, which serialises dict keys as XML
    element NAMES -- neither is a legal name, and the failure surfaces as a
    whole-save rollback.

    All five sub-dicts must be present (`subDict`, LagrangianSchemes.C:62); an
    empty body is legal and is what the tutorials write for `averagingSchemes`.
    """

    def __init__(self, rname, cloud, twoWay: bool):
        super().__init__(FileSystem.caseRoot(),
                         self.systemLocation(Path(rname) / 'Lagrangian' / cloud.name).as_posix(),
                         'LagrangianSchemes')
        self._cloud = cloud
        self._twoWay = twoWay

    def build(self):
        if self._data is not None:
            return self
        solution = self._cloud.lagrangian_solution or {}
        schemes = self._cloud.lagrangian_schemes or {}

        spSchemes = {'default': 'none'}
        for spec in (self._cloud.lagrangian_models or {}).values():
            if not isinstance(spec, dict):
                continue
            coeff = _SP_COEFF_BY_MODEL.get(spec.get('type'))
            if not coeff:
                continue
            spSchemes[f'Sp({coeff},U)'] = 'implicit'
            if self._twoWay:
                # Two-way coupling also feeds the reaction back into the
                # carrier momentum equation, explicitly.
                spSchemes[f'Sp({coeff},Uc)'] = 'explicit'

        # cloud.C:538 reads `tracking` with no default; cloud.C:504-505 accepts linear | parabolic.
        from foamflow.openfoam.v13.services.lagrangian_validation_service import tracking_message as _tm, ddt_message as _dm
        _tracking = schemes.get('tracking') or solution.get('tracking') or ''
        _ddt = schemes.get('ddt') or solution.get('ddt') or ''  # LagrangianSchemes.C:221-229: no default
        self._data = {
            'tracking': _tracking if _tracking in ('linear', 'parabolic') else _refuse(_tm(self._cloud)),
            'ddtSchemes': {
                'default': _ddt if _ddt in ('Euler', 'CrankNicolson') else _refuse(_dm(self._cloud))},
            'SpSchemes': spSchemes,
            'averagingSchemes': {},
            'interpolationSchemes': {'default': 'cell', 'Uc': 'cellPoint'},
            # Accumulation is what carries parcel quantities back onto the mesh,
            # so it is only meaningful for a two-way cloud.
            'accumulationSchemes': {'".*"': 'cellPoint'} if self._twoWay else {},
        }
        return self


class LagrangianSolutionDict(DictionaryFile):
    """system/Lagrangian/<cloud>/LagrangianSolution.

    `maxTimeStepFraction`, `maxCellLengthScaleFraction` and `nCorrectors` are
    unconditional lookups (`cloud.C:685-688`). `outerCorrectors` is read only in
    the fvModel context and only when the PIMPLE loop has more than one outer
    corrector (`cloud.C:641-659`), so emitting it for a function-object cloud
    would be a key the solver never reads.
    """

    def __init__(self, rname, cloud, twoWay: bool):
        super().__init__(FileSystem.caseRoot(),
                         self.systemLocation(Path(rname) / 'Lagrangian' / cloud.name).as_posix(),
                         'LagrangianSolution')
        self._cloud = cloud
        self._twoWay = twoWay

    def build(self):
        if self._data is not None:
            return self
        solution = self._cloud.lagrangian_solution or {}
        data = {}
        if self._twoWay and 'outerCorrectors' in solution:
            data['outerCorrectors'] = solution['outerCorrectors']
        data['maxTimeStepFraction'] = solution.get('maxTimeStepFraction', '0.3')
        data['maxCellLengthScaleFraction'] = solution.get(
            'maxCellLengthScaleFraction', '0.3')
        data['nCorrectors'] = solution.get('nCorrectors', '0')
        self._data = data
        return self


# -- Raw overrides (rawV13Blocks) -------------------------------------------
# DPMDialog's Advanced tab stores free text per target file
# (`rawV13Blocks/block/targetFile`), offering the four files below without the
# `<cloud>` directory. Each writer deep-merges the blocks that name its file,
# with or without that directory, the way CloudProperties._applyRawV13Blocks
# does for the legacy dictionary (a `null`/`none` leaf deletes a dict/list key).
# A massive cloud's physicalProperties must not exist (see the class), so an
# override never creates it; the other files take the override even when the
# writer itself would write nothing (LagrangianModels with no models).

def _rawTargets(cloud, folder: str, fileName: str) -> set:
    name = getattr(cloud, 'name', '') or 'cloud'
    return {f'{folder}/Lagrangian/{fileName}', f'{folder}/Lagrangian/{name}/{fileName}'}


def _mergeRaw(dst: dict, src: dict):
    for k, v in src.items():
        if isinstance(v, str) and v.strip().lower() in ('null', 'none') \
                and k in dst and isinstance(dst.get(k), (dict, list)):
            del dst[k]
        elif isinstance(v, dict) and isinstance(dst.get(k), dict):
            _mergeRaw(dst[k], v)
        else:
            dst[k] = v


def applyRawV13Blocks(data, cloud, folder: str, fileName: str):
    """`data` with every raw block naming folder/Lagrangian[/<cloud>]/fileName
    merged in; `data` unchanged (possibly None) when no block names it."""
    blocks = getattr(cloud, 'raw_blocks', None) or []
    targets = _rawTargets(cloud, folder, fileName)
    merged = None
    for block in blocks:
        tgt = str(getattr(block, 'target_file', '') or '').strip().replace('\\', '/').lstrip('/')
        content = getattr(block, 'content', '') or ''
        if tgt not in targets or not content.strip():
            continue
        from foamflow.openfoam.boundary_conditions.boundary_condition import BoundaryCondition
        try:
            parsed = BoundaryCondition._parse_custom_bc_text(content)
        except Exception as exc:
            writer_fault('v13_writers.applyRawV13Blocks', exc, dropped=True); logger.warning('rawV13Blocks: unparsable block for %s/%s -- skipped',
                           getattr(cloud, 'name', ''), fileName)
            continue
        if isinstance(parsed, dict):
            if merged is None:
                merged = dict(data) if isinstance(data, dict) else {}
            _mergeRaw(merged, parsed)
    return data if merged is None else (merged or None)


def _withRawBlocks(cls, folder: str, fileName: str, onlyWhenWritten: bool = False):
    built = cls.build

    def build(self):
        fresh = self._data is None
        built(self)
        if fresh and not (onlyWhenWritten and self._data is None):
            self._data = applyRawV13Blocks(self._data, self._cloud, folder, fileName)
        return self
    build.__doc__ = built.__doc__
    cls.build = build


_withRawBlocks(LagrangianModelsDict, 'constant', 'LagrangianModels')
_withRawBlocks(LagrangianPhysicalProperties, 'constant', 'physicalProperties', onlyWhenWritten=True)
_withRawBlocks(LagrangianSchemesDict, 'system', 'LagrangianSchemes')
_withRawBlocks(LagrangianSolutionDict, 'system', 'LagrangianSolution')


def _refuse(message):
    """T9 R1: an unknown or blank cloud tracking scheme is refused, never written as linear."""
    raise ValueError(message)
