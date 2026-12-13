#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""OpenFOAM v13 (Foundation) boundary-condition catalog.

Single source of truth for "what patch-field types are legal in OpenFOAM v13".
Backed by ``resources/configurations/bc_database_v13.yaml`` (vetted against the
Foundation v13 source tree at ``/opt/openfoam13/src``; see WS-G of the BC v13
cleanup plan). Used by:

  * the config-validation / allow-list invariant test (no writer may emit a
    patch type outside this catalog),
  * the Custom BC editor (field-filtered patch-type picker + templated insert),
  * any pre-launch lint of generated dictionaries.

This module is read-only and cached; it never mutates the YAML.
"""

import logging
import threading

import yaml

from resources import resource

logger = logging.getLogger(__name__)

_RESOURCE = 'configurations/bc_database_v13.yaml'

_lock = threading.Lock()
_entries = None          # list[dict] as loaded from YAML
_by_name = None          # dict[str, dict]


def _load():
    global _entries, _by_name
    if _entries is not None:
        return
    with _lock:
        if _entries is not None:
            return
        entries = []
        try:
            path = resource.file(_RESOURCE)
            with open(path, 'r', encoding='utf-8') as f:
                data = yaml.safe_load(f) or {}
            entries = data.get('boundary_conditions', []) or []
        except Exception:
            logger.exception('Failed to load v13 BC catalog from %s', _RESOURCE)
            entries = []
        _entries = entries
        _by_name = {e.get('name'): e for e in entries if e.get('name')}


def all_entries():
    """Return the full list of catalog entries (list of dicts)."""
    _load()
    return list(_entries)


def names():
    """Return the set of all valid v13 patch-field type names."""
    _load()
    return set(_by_name.keys())


def is_valid_patchfield(name):
    """True if ``name`` is a patch-field type valid in OpenFOAM v13.

    A namespaced name (e.g. ``compressible::alphatWallFunction``) must be
    written in full: OpenFOAM 13 registers the full TypeName, so the bare tail
    of a namespaced type is not valid (FA-RF-005).
    """
    if not name:
        return False
    _load()
    if name in _by_name:
        return True
    # FF-0902: no namespace fallback; v13 registers a namespaced patchField under its full TypeName
    # (compressible::alphatWallFunction ...), listed so in the catalog: `bogus::fixedValue` is not valid.
    return False


def describe(name):
    """Return the human-readable description for ``name`` (or '')."""
    _load()
    entry = _by_name.get(name)
    return entry.get('description', '') if entry else ''


def parameters(name, field=None):
    """Return the example/required parameters dict for ``name`` (or {})."""
    _load()
    entry = _by_name.get(name)
    return _forField(entry, dict(entry.get('parameters', {})), field) if entry else {}


def _applies_to_solver(entry, solver_module):
    """True if ``entry`` applies to ``solver_module``.

    Entries with no ``solver_modules`` list, or one containing the literal
    'all', apply to every solver. ``solver_module`` of None/'' disables the
    filter (all entries pass).
    """
    if not solver_module:
        return True
    mods = entry.get('solver_modules')
    if not mods or 'all' in mods:
        return True
    return solver_module in mods


def entries_for_field(field, solver_module=None, patch_type=None):
    """Return catalog entries applicable to ``field`` (e.g. 'U', 'p', 'k').

    Entries with no ``fields`` list, or containing the literal 'all', are
    treated as applicable to every field. ``field`` of None/'' returns all
    fields. When ``solver_module`` is given, entries whose ``solver_modules``
    list excludes it (and is not 'all') are filtered out — so the Custom BC
    editor can show only patch types valid for the active solver. When
    ``patch_type`` (the mesh patch type, e.g. 'wall') is given, entries whose
    ``patch_types`` list excludes it are filtered out.
    """
    _load()
    out = []
    # phase fields (alpha.water, k.air) are filed under their base name
    base = field.split('.')[0] if field else field
    for e in _entries:
        if e.get('offered') is False:  # D9: kept readable, never listed
            continue
        fields = e.get('fields')
        # FA-RP1-5: a phase file (U.air, alpha.water) takes its base field's types.
        if field and not (not fields or 'all' in fields or field in fields
                          or base in fields):
            continue
        if not _applies_to_solver(e, solver_module):
            continue
        if e.get('requires') and not requirement_met(e['requires']):
            continue
        if patch_type and not _admitted_on(e, patch_type):
            continue
        out.append(e)
    if patch_type in _CONSTRAINT_PATCH_TYPES and not any(e.get('name') == patch_type for e in out):
        # a constraint patch always takes its own patchField, whatever the field
        out.append({'name': patch_type, 'fields': ['all'], 'patch_types': [patch_type],
                    'description': patch_type + ' constraint', 'parameters': {},
                    'solver_modules': ['all']})
    return out


def requirement_met(requirement):
    """FA-RP1-2: True when the case has the companion a catalog type needs.

    * ``mappedPatch``  - a mapped polyPatch in the mesh (mappedFlowRateVelocity
      reads the neighbour through mappedPatchBase);
    * ``kineticTheory`` - a kinetic-theory granular phase
      (JohnsonJacksonParticleSlip looks up kineticTheoryModel fields);
    * ``wallBoiling`` - a wallBoiling fvModel (alphatBoilingWallFunctionFvPatch
      ScalarField.C:61-66 stops without one).
    Without an open case nothing is offered for these types.
    """
    try:
        if requirement == 'mappedPatch':
            import re
            from foamflow.openfoam.file_system import FileSystem
            root = FileSystem.caseRoot() / 'constant'
            for f in root.glob('**/polyMesh/boundary'):
                # mappedPolyPatch.H:75 "mapped", mappedWallPolyPatch.H:73 "mappedWall"
                if re.search(r'\btype\s+mapped(Wall)?\s*;',
                             f.read_text(encoding='utf-8', errors='replace')):
                    return True
            return False
        from foamflow.coredb import coredb
        db = coredb.CoreDB()
        if requirement == 'kineticTheory':
            from foamflow.openfoam.constant.granular_phase import GranularPhaseConfig
            return any(GranularPhaseConfig.hasGranularPhase(r) for r in db.getRegions())
        if requirement == 'wallBoiling':
            import re
            from foamflow.coredb.models_db import ModelsDB
            fv = ModelsDB.getConstantFvModels(db) or {}
            text = '\n'.join(str(fv.get(k) or '') for k in ('wallBoilingModels', 'additionalModels', 'expertRaw'))
            return bool(re.search(r'\bwallBoiling\b', text))
    except Exception:
        logger.debug('catalog requirement %s not evaluated', requirement, exc_info=True)
    return False


# RV-X6-4 (FA-RP1-6). The OpenFOAM 13 patch-field constraints:
# - a patch whose type has a patchField of the same name (the constraint types)
#   takes that patchField; any other type stops the run with "inconsistent patch
#   and patchField types" unless the dictionary names `patchType`
#   (fvPatchFieldNew.C:154-172), as the jump types on a cyclic do;
# - a constraint patchField refCasts its patch (cyclicFvPatchField.C:40,
#   internalFvPatchField.C:54), so it is never offered on a plain patch or wall;
# - of the wall types only the nut wall functions check for a wall patch
#   (nutWallFunctionFvPatchScalarField.C:41-52); noSlip and the rest do not;
# - OpenFOAM 13 has no cyclicAMI / cyclicACMI patch, so nothing is valid there.
_CONSTRAINT_PATCH_TYPES = frozenset({
    'cyclic', 'cyclicSlip', 'nonConformalCyclic', 'nonConformalError', 'processor',
    'processorCyclic', 'nonConformalProcessorCyclic', 'symmetry', 'symmetryPlane',
    'empty', 'wedge', 'internal'})
_WALL_PATCH_TYPES = frozenset({'wall', 'mappedWall', 'nonConformalMappedWall'})
_NO_V13_PATCH_TYPES = frozenset({'cyclicAMI', 'cyclicACMI'})


def _admitted_on(entry, patch_type):
    name = entry.get('name', '')
    pts = entry.get('patch_types') or []
    if patch_type in _NO_V13_PATCH_TYPES:
        return False
    if patch_type in _CONSTRAINT_PATCH_TYPES:
        return name == patch_type or patch_type in pts or (
            patch_type == 'symmetry' and 'symmetryPlane' in pts)
    if name in _CONSTRAINT_PATCH_TYPES:
        return False
    if pts and all(t in _CONSTRAINT_PATCH_TYPES for t in pts):
        return False        # the jump types: cyclic-derived
    if name.startswith('nut') and name.endswith('WallFunction'):
        return patch_type in _WALL_PATCH_TYPES
    return True




def optional_parameters(name, field=None):
    """Return the OPTIONAL keys v13 reads for ``name`` as {key: template value}.

    These are keys the v13 constructor reads with a default (``lookupOrDefault``,
    ``readIfPresent``, ``found``): never written unless the user switches them on.
    Entries without an ``optional`` list return {}.
    """
    _load()
    entry = _by_name.get(name)
    return _forField(entry, dict((entry or {}).get('optional') or {}), field)


def source_of(name):
    """Return the v13 source ``file:line`` the entry's keys were read from (or '')."""
    _load()
    entry = _by_name.get(name)
    return str((entry or {}).get('source') or '') if entry else ''


def build_text(name, values=None, optional=(), field=None):
    """Build the dictionary text of ``name`` from the catalog.

    Every required key (``parameters``) is written, with ``values[key]`` when
    given, else its template default; of the optional keys only those named in
    ``optional`` are written. Nothing else is ever written, so the dictionary
    holds exactly the keys v13 reads for the type.
    """
    _load()
    values = values or {}
    if name not in _by_name:
        return '{' + chr(10) + '    type  %s;' % name + chr(10) + '}'
    lines = ['{', '    type  %s;' % name]
    replaced = replaced_by(name, optional)  # FA-A25-1: omega/rpm either-or
    for k, v in parameters(name, field).items():
        if k not in replaced:
            lines.append('    %s  %s;' % (k, values.get(k, v)))
    opt = optional_parameters(name, field)
    for k in optional:
        if k in opt:
            lines.append('    %s  %s;' % (k, values.get(k, opt[k])))
    lines.append('}')
    return chr(10).join(lines)


def example_text(name):
    """Build a ready-to-edit OpenFOAM dictionary skeleton for ``name``.

    e.g. ``{\n    type  inletOutlet;\n    inletValue  uniform 0;\n}``
    """
    return build_text(name)


def reload():
    """Drop the cache (e.g. for tests that patch the YAML)."""
    global _entries, _by_name
    with _lock:
        _entries = None
        _by_name = None


# FA-A25-1. Per-field-type templates and either-or key pairs. An entry's
# ``vector_templates`` replace its defaults on a vector field (U), so one
# entry serves both kinds (turbulentInletFvPatchField.C:40-41 reads Type
# values). ``either_or`` pairs are keys v13 refuses together (omega1.C:40-44):
# ticking the optional one drops the required one.
_VECTOR_FIELDS = ('U',)


def _isVectorField(field) -> bool:
    return bool(field) and str(field).split('.')[0] in _VECTOR_FIELDS


def _forField(entry, templates, field):
    if entry and _isVectorField(field):
        for k, v in (entry.get('vector_templates') or {}).items():
            if k in templates:
                templates[k] = v
    return templates


def either_or_pairs(name):
    _load()
    entry = _by_name.get(name) or {}
    return [tuple(p) for p in (entry.get('either_or') or []) if len(p) == 2]


def replaced_by(name, optional) -> set:
    """Required keys dropped because their either-or partner is ticked."""
    chosen = set(optional or ())
    required = set(parameters(name))
    out = set()
    for a, b in either_or_pairs(name):
        if a in chosen and b in required:
            out.add(b)
        elif b in chosen and a in required:
            out.add(a)
    return out

# FA-A79-18: field-rank-aware defaults.  The catalog's example values are
# written for a scalar field; these keys are Field<Type> or Function1<Type> in
# OpenFOAM 13, so a vector field (U) needs vector defaults:
#   mixed refValue/refGradient       mixedFvPatchField.H:88-91 (valueFraction :94 stays scalar)
#   fixedProfile profile             fixedProfileFvPatchField.H:108
#   uniformFixedGradient             uniformFixedGradientFvPatchField.H:82
#   fixedMeanOutletInlet meanValue   fixedMeanOutletInletFvPatchField.H:87
#   advective / waveTransmissive     advectiveFvPatchField.H:107 (Type fieldInf_)
#   outletInlet outletValue          outletInletFvPatchField.H (Field<Type>)
#   any 'value'                      fvPatchField<Type> value
import re  # noqa: E402  FA-A79-18

_TYPE_VALUED = {
    'mixed': ('refValue', 'refGradient'),
    'fixedProfile': ('profile',),
    'outletInlet': ('outletValue',),
    'uniformFixedGradient': ('uniformGradient',),
    'fixedMeanOutletInlet': ('meanValue',),
    'advective': ('fieldInf',),
    'waveTransmissive': ('fieldInf',),
}
_SCALAR_DEFAULT = re.compile(r'^(uniform|constant)\s+([-+0-9.eE]+)\s*$')


def field_rank(field):
    """'vector' for a velocity field (U, or a phase velocity U.<phase>), else 'scalar'."""
    f = str(field or '')
    return 'vector' if f == 'U' or f.startswith('U.') else 'scalar'


def _vector_default(text):
    m = _SCALAR_DEFAULT.match(str(text))
    if m:
        v = m.group(2)
        return '%s (%s %s %s)' % (m.group(1), v, v, v)
    if str(text).startswith('table'):
        return re.sub(r'\(\s*([-+0-9.eE]+)\s+([-+0-9.eE]+)\s*\)',
                      lambda p: '(%s (%s %s %s))' % (p.group(1), p.group(2), p.group(2), p.group(2)),
                      str(text))
    return text


def _for_field(name, params, field):
    if field_rank(field) != 'vector':
        return params
    keys = set(_TYPE_VALUED.get(name, ())) | {'value'}
    return {k: (_vector_default(v) if k in keys else v) for k, v in params.items()}


def parameters_for_field(name, field):
    """``parameters(name)`` with defaults of the field's rank (FA-A79-18)."""
    return _for_field(name, parameters(name, field), field)


def optional_parameters_for_field(name, field):
    """``optional_parameters(name)`` with defaults of the field's rank (FA-A79-18)."""
    return _for_field(name, optional_parameters(name, field), field)
