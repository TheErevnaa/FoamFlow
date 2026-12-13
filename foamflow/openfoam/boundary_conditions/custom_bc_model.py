#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""First-class custom boundary-condition model (WS-H, increments H1/H4).

This is the structured successor to the anonymous, per-boundary
``CustomBCStore`` override. It introduces the three concepts fixed by the plan's
decision D8:

    Custom Field BC   - one field's OpenFOAM patchField dictionary (the atom).
    Custom Boundary Preset
                      - a named, reusable boundary-level recipe: a bundle of
                        Custom Field BCs plus provenance + solver/field
                        compatibility metadata.
    Custom Boundary Instance
                      - a specific patch's application of a Preset, which may be
                        *detached* into a local copy by editing it (fork-on-edit).

Storage notes
-------------
To avoid an XSD schema change for free-form OpenFOAM dictionary text (the same
reason ``CustomBCStore`` chose a JSON sidecar), this model persists to the **same
file** as ``CustomBCStore`` — ``custom_boundary_conditions.json`` in the case
root — using a superset layout that the legacy store can still read:

    {
      "__presets__": { "<name>": { ...preset... }, ... },
      "<bcid>": {
          "preset":   "<name>" | null,
          "detached": bool,
          "fields":   { "<field>": "<dict text>" },
          "enabled":  bool          # legacy CustomBCStore key; IGNORED here
      },
      ...
    }

Legacy files written by ``CustomBCStore`` (``{"<bcid>": {"enabled", "fields"}}``,
no ``__presets__``) load transparently: each non-empty field is treated as a
Custom Field BC on a detached-style instance.

Generation contract (decision D10)
----------------------------------
There is **no hidden override layer and no separate enable gate**: a field is
emitted as custom **iff** it is present in :meth:`effective_field_bcs` for that
boundary — i.e. iff its visible state is "Custom". The legacy ``enabled`` flag is
retained on disk only so the not-yet-reworked editor UI keeps functioning; it
does not affect what the generator writes.
"""

import json
import os
import logging
import re
from pathlib import Path

logger = logging.getLogger(__name__)


PRESETS_KEY = '__presets__'
FIELD_BCS_KEY = '__field_bcs__'

# Bumped when the on-disk layout changes. A file without a version is a legacy
# CustomBCStore sidecar ({bcid: {enabled, fields}}); loading it is a one-time
# migration (H7) — surfaced via was_migrated_from_legacy()/migrated_boundaries()
# and cleared by stamping the version on the next save().
SCHEMA_VERSION = 3

# Provenance tiers (decision D11). Only these are eligible for promotion into the
# normal "Change Boundary Type" picker; 'user' presets live in the advanced /
# custom library and are not shown there by default.
PROVENANCE_TUTORIAL = 'tutorial'
PROVENANCE_BUILTIN = 'builtin'
PROVENANCE_LIBRARY = 'library-approved'
PROVENANCE_USER = 'user'

PROMOTABLE_PROVENANCE = frozenset({
    PROVENANCE_TUTORIAL, PROVENANCE_BUILTIN, PROVENANCE_LIBRARY,
})
ALL_PROVENANCE = PROMOTABLE_PROVENANCE | {PROVENANCE_USER}


# Picker-render compatibility states (D9.D).
COMPAT_ENABLED = 'enabled'
COMPAT_WARNING = 'warning'
COMPAT_DISABLED = 'disabled'


def resolve_preset_compatibility(preset: dict, *, geometry=None,
                                 solver_module=None, available_fields=None,
                                 gateable_fields=None):
    """Resolve a Preset's picker state against the live case (decision D9.D).

    Returns ``(state, reason)`` where state is one of COMPAT_ENABLED /
    COMPAT_WARNING / COMPAT_DISABLED. ``None`` context values skip that check;
    empty preset metadata lists mean "no restriction". A missing *required*
    field (or geometry / solver mismatch) disables; a missing *optional* field
    warns; otherwise enabled.

    ``gateable_fields`` limits field-presence checks to fields we can determine
    authoritatively (e.g. turbulence/energy fields). Required fields outside
    that set are not gated — this avoids wrongly disabling presets that need
    fields whose presence we can't resolve (multiphase ``alpha.*``, scalars, …).
    """
    required = preset.get('required_fields', []) or []
    optional = preset.get('optional_fields', []) or []
    allowed_geo = preset.get('allowed_geometry', []) or []
    allowed_solvers = preset.get('allowed_solver_modules', []) or []

    # FA-RL1-12: FoamFlow has no movingMesh module (it moves the mesh inside
    # every module); a movingMesh tutorial preset fits any case that writes
    # pointDisplacement (SnakeRiverCanyon/0/pointDisplacement).
    if (list(allowed_solvers) == ['movingMesh'] and available_fields is not None
            and 'pointDisplacement' in available_fields):
        allowed_solvers = []
    if allowed_geo and geometry is not None and geometry not in allowed_geo:
        return COMPAT_DISABLED, f'requires geometry: {", ".join(allowed_geo)}'
    if allowed_solvers and solver_module is not None and solver_module not in allowed_solvers:
        return COMPAT_DISABLED, f'requires solver: {", ".join(allowed_solvers)}'

    if available_fields is not None:
        def gated(f):
            return gateable_fields is None or f in gateable_fields
        # FA-RF3-12: a phase-qualified field (U.air, alpha.water, T.liquid)
        # names a phase; the case's phases are the alpha.<phase> fields it has.
        # A preset whose phase the case does not have would have that field
        # dropped, so it is disabled rather than offered.
        phases = {f.split('.', 1)[1] for f in available_fields if f.startswith('alpha.')}
        # Only when the case's phases are known (an alpha.<phase> listed);
        # an unresolved field list keeps the not-gated default.
        foreign = sorted(f for f in required if phases and '.' in f
                         and f.split('.', 1)[1] not in phases)
        if foreign:
            return COMPAT_DISABLED, f'needs phase field(s) the case does not have: {", ".join(foreign)}'
        missing_required = [f for f in required if gated(f) and f not in available_fields]
        if missing_required:
            return COMPAT_DISABLED, f'missing required field(s): {", ".join(missing_required)}'
        missing_optional = [f for f in optional if gated(f) and f not in available_fields]
        if missing_optional:
            return COMPAT_WARNING, f'optional field(s) unavailable: {", ".join(missing_optional)}'

    return COMPAT_ENABLED, ''


def picker_presets(model, *, geometry=None, solver_module=None,
                   available_fields=None, gateable_fields=None):
    """Presets eligible for the *normal* picker (D11) with their compatibility.

    Returns a list of ``(name, state, reason)`` for presets whose provenance is
    promotable (``is_picker_eligible``), each resolved against the case context.
    FA-A37-12: the user's own ('user'-provenance) presets are listed too; they are
    resolved against the case like any other preset.
    """
    out = []
    for name in model.list_presets():
        if not (model.is_picker_eligible(name) or (model._preset_record(name) or {}).get('provenance') == PROVENANCE_USER):  # FA-A37-12
            continue
        state, reason = resolve_preset_compatibility(
            model.get_preset(name), geometry=geometry,
            solver_module=solver_module, available_fields=available_fields,
            gateable_fields=gateable_fields)
        out.append((name, state, reason))
    return out


def extract_patchfield_type(text: str):
    """Return the patchField ``type`` declared in a custom dict text, or None."""
    if not text:
        return None
    m = re.search(r'\btype\b\s+([A-Za-z0-9_:]+)\s*;', text)
    if m:
        return m.group(1)
    # Brace-less "type X" without trailing semicolon (lenient).
    m = re.search(r'\btype\b\s*[:=]?\s*([A-Za-z0-9_:]+)', text)
    return m.group(1) if m else None


class CustomBCModel:
    """Project-scoped registry of custom Presets and per-boundary Instances."""

    STORE_FILENAME = 'custom_boundary_conditions.json'

    def __init__(self, case_root: Path, include_library: bool = False):
        self.case_root = Path(case_root)  # identity for per-case cache checks
        self._path = Path(case_root) / self.STORE_FILENAME
        self._presets: dict = {}          # project-owned (persisted)
        self._field_bcs: dict = {}        # named field-scoped Field BCs (persisted)
        self._library: dict = {}          # bundled tutorial presets (read-only)
        self._instances: dict = {}   # bcid_str -> {preset, detached, fields, enabled}
        self._migrated_legacy: list = []  # bcids migrated from a legacy sidecar (H7)
        if include_library:
            try:
                from foamflow.openfoam.v13 import preset_library
                self._library = preset_library.library_presets()
            except Exception:
                logger.exception('Failed to load bundled preset library')
                self._library = {}
        self._load()

    def _preset_record(self, name: str):
        """Resolve a preset by name: project-owned wins over the bundled library."""
        return self._presets.get(name) or self._library.get(name)

    # ------------------------------------------------------------------ load/save
    def _load(self):
        if not self._path.exists():
            return
        try:
            with open(self._path, 'r', encoding='utf-8') as f:
                data = json.load(f)
        except (json.JSONDecodeError, OSError) as e:
            logger.warning(f'Failed to load custom BC model: {e}'); self.load_error = f'{self._path}: {e}'  # noqa: E702; FA-A56-11
            return

        if not isinstance(data, dict):
            self.load_error = f'{self._path}: not a JSON object'; return  # noqa: E702; FA-A56-11

        # A file without a version marker is a legacy CustomBCStore sidecar:
        # loading it migrates its per-field entries into visible Instances (H7).
        is_legacy = 'version' not in data

        self._presets = dict(data.get(PRESETS_KEY, {}))
        self._field_bcs = dict(data.get(FIELD_BCS_KEY, {}))
        for key, entry in data.items():
            if key in (PRESETS_KEY, FIELD_BCS_KEY, 'version') or not isinstance(entry, dict):
                continue
            if is_legacy and entry.get('fields'):
                self._migrated_legacy.append(key)
            # bcid entry — accept both the new layout and the legacy
            # {"enabled", "fields"} shape written by CustomBCStore.
            self._instances[key] = {
                'preset': entry.get('preset'),
                'detached': bool(entry.get('detached', False)),
                'fields': dict(entry.get('fields', {})),
                'enabled': bool(entry.get('enabled', False)),
            }
            bindings = entry.get(BINDINGS_KEY)
            if isinstance(bindings, dict) and bindings:
                self._instances[key][BINDINGS_KEY] = {
                    str(f): dict(r) for f, r in bindings.items() if isinstance(r, dict)}

    def was_migrated_from_legacy(self) -> bool:
        """True if this load migrated a versionless legacy sidecar (H7)."""
        return bool(self._migrated_legacy)

    def migrated_boundaries(self) -> list:
        """bcids whose per-field customs were migrated from a legacy sidecar."""
        return list(self._migrated_legacy)

    def save(self, strict: bool = False):
        """Write the sidecar atomically (temp file + ``os.replace``).

        ``strict`` re-raises the OSError instead of logging it, so a caller
        with a rollback (the boundary-expressions API) can refuse the save.
        """
        data = self.to_json()
        tmp = self._path.with_name(self._path.name + '.tmp')
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            with open(tmp, 'w', encoding='utf-8') as f:
                json.dump(data, f, indent=2, ensure_ascii=False)
            os.replace(tmp, self._path)
        except OSError as e:
            try:
                tmp.unlink()
            except OSError:
                pass
            if strict:
                raise
            logger.error(f'Failed to save custom BC model: {e}')

    # ------------------------------------------------------------------ Field BCs
    def list_field_bcs(self, field_scope: str | None = None) -> list[str]:
        """List saved named Custom Field BCs, optionally filtered by field."""
        if field_scope is None:
            return sorted(self._field_bcs)
        return sorted(
            name for name, rec in self._field_bcs.items()
            if rec.get('field_scope') == field_scope)

    def get_field_bc(self, name: str) -> dict | None:
        """Return a saved named Field BC record, or None."""
        rec = self._field_bcs.get(name)
        return dict(rec) if rec is not None else None

    def add_field_bc(self, name: str, field_scope: str, text: str,
                     provenance: str = PROVENANCE_USER, origin: str = '',
                     validate: bool = True) -> None:
        """Create or replace a named, reusable field-scoped Field BC (D12).

        Named Field BCs are reusable atoms for per-field dropdowns only. They
        are intentionally stored outside ``__presets__`` so they can never be
        promoted into the whole-patch Change Type picker by the preset resolver.
        """
        if not name or not name.strip():
            raise ValueError('field BC name must be non-empty')
        if not field_scope or not field_scope.strip():
            raise ValueError('field scope must be non-empty')
        if provenance not in ALL_PROVENANCE:
            raise ValueError(f'unknown provenance {provenance!r}')
        if not text or not text.strip():
            raise ValueError('field BC dictionary must be non-empty')

        ptype = extract_patchfield_type(text)
        if ptype is None:
            raise ValueError(f'field BC {name!r} has no patchField type')
        if validate:
            from foamflow.openfoam.v13 import bc_catalog
            if not bc_catalog.is_valid_patchfield(ptype):
                raise ValueError(
                    f'field BC {name!r} uses non-v13 patch type {ptype!r}')

        self._field_bcs[name] = {
            'name': name,
            'field_scope': field_scope,
            'patchField_type': ptype,
            'dictionary': text,
            'provenance': provenance,
            'origin': origin,
        }

    def remove_field_bc(self, name: str) -> None:
        self._field_bcs.pop(name, None)

    def apply_field_bc(self, bcid, name: str) -> None:
        """Apply a saved Field BC to its scoped field on a boundary."""
        rec = self._field_bcs.get(name)
        if rec is None:
            raise KeyError(name)
        self.set_field_custom(bcid, rec['field_scope'], rec['dictionary'])

    # --------------------------------------------------------------------- presets
    def list_presets(self) -> list[str]:
        return sorted(set(self._presets) | set(self._library))

    def get_preset(self, name: str) -> dict | None:
        preset = self._preset_record(name)
        return dict(preset) if preset is not None else None

    def add_preset(self, name: str, field_bcs: dict,
                   provenance: str = PROVENANCE_USER, origin: str = '',
                   required_fields=None, optional_fields=None,
                   allowed_geometry=None, allowed_solver_modules=None,
                   validate: bool = True) -> None:
        """Create or replace a Preset.

        ``field_bcs`` maps field name -> raw patchField dict text. When
        ``validate`` is set, every field's declared ``type`` must be a valid v13
        catalog patchField (decision D8 / H1) — otherwise ValueError is raised.
        """
        if not name or not name.strip():
            raise ValueError('preset name must be non-empty')
        if provenance not in ALL_PROVENANCE:
            raise ValueError(f'unknown provenance {provenance!r}')
        if not field_bcs:
            raise ValueError('a preset must define at least one field BC')

        if validate:
            from foamflow.openfoam.v13 import bc_catalog
            for field, text in field_bcs.items():
                ptype = extract_patchfield_type(text)
                if ptype is None:
                    raise ValueError(f'field {field!r} has no patchField type')
                if not bc_catalog.is_valid_patchfield(ptype):
                    raise ValueError(
                        f'field {field!r} uses non-v13 patch type {ptype!r}')

        self._presets[name] = {
            'provenance': provenance,
            'origin': origin,
            'field_bcs': dict(field_bcs),
            'required_fields': list(required_fields or []),
            'optional_fields': list(optional_fields or []),
            'allowed_geometry': list(allowed_geometry or []),
            'allowed_solver_modules': list(allowed_solver_modules or []),
        }

    def remove_preset(self, name: str) -> None:
        self._presets.pop(name, None)

    def is_picker_eligible(self, name: str) -> bool:
        """D11: only tutorial/builtin/library-approved presets may be promoted
        into the normal picker. (Compatibility against the live case manifest is
        resolved separately, at picker-render time — H3.)"""
        preset = self._preset_record(name)
        return bool(preset) and preset.get('provenance') in PROMOTABLE_PROVENANCE

    # ------------------------------------------------------------------- instances
    def _instance(self, bcid) -> dict:
        return self._instances.setdefault(str(bcid), {
            'preset': None, 'detached': False, 'fields': {}, 'enabled': False})

    def apply_preset(self, bcid, name: str) -> None:
        """Apply a Preset to a boundary, creating a linked Instance (D9.B)."""
        if self._preset_record(name) is None:
            raise KeyError(name)
        self._instances[str(bcid)] = {
            'preset': name, 'detached': False, 'fields': {}, 'enabled': True}

    def set_field_custom(self, bcid, field: str, text: str) -> None:
        """Set one field's custom dict on a boundary (fork-on-edit, D9.B).

        If the boundary is currently a *linked* Preset Instance, this first
        **detaches** it into a local copy (so the Preset definition is never
        mutated by a per-patch edit), then applies the field edit.
        """
        inst = self._instance(bcid)
        if inst.get('preset') and not inst.get('detached'):
            preset = self._preset_record(inst['preset']) or {}
            inst['fields'] = dict(preset.get('field_bcs', {}))
            inst['detached'] = True
        inst['fields'][field] = text
        inst['enabled'] = True
        # An executable expression binding owns exactly the text it generated:
        # any other text written to the field (a hand edit, a preset) unbinds it.
        rec = (inst.get(BINDINGS_KEY) or {}).get(field)
        if rec is not None and rec.get('generated_sha256') != _text_sha256(text):
            inst[BINDINGS_KEY].pop(field, None)

    def clear_field(self, bcid, field: str) -> None:
        """Revert one field back to standard (remove its custom dict).

        If the boundary is a *linked* Preset Instance, reverting one field must
        not silently drop the others: materialize the preset into a detached
        copy first (fork-on-edit), then remove just this field. A field the
        preset doesn't define is a no-op and leaves the link intact.
        """
        inst = self._instances.get(str(bcid))
        if not inst:
            return
        if inst.get('preset') and not inst.get('detached'):
            preset_fields = (self._preset_record(inst['preset']) or {}).get('field_bcs', {})
            if field not in preset_fields:
                return  # nothing to clear; don't gratuitously detach
            inst['fields'] = dict(preset_fields)
            inst['detached'] = True
        inst.get('fields', {}).pop(field, None)
        (inst.get(BINDINGS_KEY) or {}).pop(field, None)

    def detach(self, bcid) -> None:
        """Force a linked Preset Instance into a local detached copy."""
        inst = self._instance(bcid)
        if inst.get('preset') and not inst.get('detached'):
            preset = self._preset_record(inst['preset']) or {}
            inst['fields'] = dict(preset.get('field_bcs', {}))
            inst['detached'] = True

    def remove_boundary(self, bcid) -> None:
        self._instances.pop(str(bcid), None)

    # ----------------------------------------------------------------- queries
    def effective_field_bcs(self, bcid) -> dict:
        """The custom field dicts in effect for a boundary, field -> text.

        - linked Preset Instance  -> the Preset's field BCs;
        - detached / ad-hoc       -> the Instance's own per-field dicts.

        Empty / whitespace-only entries are not considered custom.
        """
        inst = self._instances.get(str(bcid))
        if not inst:
            return {}
        if inst.get('preset') and not inst.get('detached'):
            preset = self._preset_record(inst['preset'])
            source = preset.get('field_bcs', {}) if preset else {}
        else:
            source = inst.get('fields', {})
        return {f: t for f, t in source.items() if t and t.strip()}

    def field_state(self, bcid, field: str) -> str:
        """'custom' if the field's visible state is custom, else 'standard'."""
        return 'custom' if field in self.effective_field_bcs(bcid) else 'standard'

    def instance_summary(self, bcid) -> dict:
        """Describe a boundary's instance for the UI (preset link + detach state)."""
        inst = self._instances.get(str(bcid))
        if not inst:
            return {'preset': None, 'detached': False, 'custom_fields': []}
        return {
            'preset': inst.get('preset'),
            'detached': bool(inst.get('detached', False)),
            'custom_fields': sorted(self.effective_field_bcs(bcid).keys()),
        }


# --------------------------------------------------------------------------- #
# Executable boundary-expression bindings (W4 BC, API_CONTRACTS §12.2)
# --------------------------------------------------------------------------- #
def _text_sha256(text) -> str:
    import hashlib
    return hashlib.sha256(str(text or '').encode('utf-8')).hexdigest()


def _set_expression_binding(self, bcid, field: str, text: str, record: dict) -> None:
    """Store a binding's generated codedFixedValue text plus its record.

    The text goes through :meth:`set_field_custom` (so generation, the
    preset fork-on-edit rule and the "Custom" field state are the ordinary
    custom-BC path); the record carries ``generated_sha256`` so a later
    hand edit of the text drops the binding.
    """
    rec = dict(record or {})
    rec['generated_sha256'] = _text_sha256(text)
    inst = self._instance(bcid)
    inst.setdefault(BINDINGS_KEY, {})[field] = rec
    self.set_field_custom(bcid, field, text)


def _expression_binding(self, bcid, field: str):
    """The binding record of ``field`` on ``bcid`` if its text is still the generated one."""
    inst = self._instances.get(str(bcid)) or {}
    rec = (inst.get(BINDINGS_KEY) or {}).get(field)
    if rec is None:
        return None
    if _text_sha256(self.effective_field_bcs(bcid).get(field)) != rec.get('generated_sha256'):
        return None
    return dict(rec)


def _expression_bindings(self) -> list:
    """``[(bcid, field, record)]`` for every live binding, sorted."""
    out = []
    for bcid in sorted(self._instances, key=str):
        for field in sorted((self._instances[bcid].get(BINDINGS_KEY) or {})):
            rec = _expression_binding(self, bcid, field)
            if rec is not None:
                out.append((bcid, field, rec))
    return out


def _remove_expression_binding(self, bcid, field: str) -> bool:
    """Unbind: revert the field to standard and drop the record."""
    inst = self._instances.get(str(bcid)) or {}
    had = field in (inst.get(BINDINGS_KEY) or {})
    self.clear_field(bcid, field)
    return had


BINDINGS_KEY = 'expressionBindings'
CustomBCModel.set_expression_binding = _set_expression_binding
CustomBCModel.expression_binding = _expression_binding
CustomBCModel.expression_bindings = _expression_bindings
CustomBCModel.remove_expression_binding = _remove_expression_binding


def _to_json(self) -> dict:
    """The sidecar content (what :meth:`save` writes)."""
    data = {
        'version': SCHEMA_VERSION,
        PRESETS_KEY: self._presets,
        FIELD_BCS_KEY: self._field_bcs,
    }
    for bcid, inst in self._instances.items():
        data[bcid] = {
            'preset': inst.get('preset'),
            'detached': bool(inst.get('detached', False)),
            'fields': dict(inst.get('fields', {})),
            'enabled': bool(inst.get('enabled', False)),
        }
        if inst.get(BINDINGS_KEY):
            data[bcid][BINDINGS_KEY] = {f: dict(r) for f, r in inst[BINDINGS_KEY].items()}
    return data


def _snapshot(self) -> tuple:
    """In-memory state + sidecar bytes, for a compensating restore (API_CONTRACTS §2.4)."""
    import copy
    try:
        raw = self._path.read_bytes()
    except OSError:
        raw = None
    return copy.deepcopy((self._presets, self._field_bcs, self._instances)), raw


def _restore(self, snap: tuple) -> None:
    """Put back a :meth:`snapshot`: the dicts and the sidecar bytes (or its absence)."""
    import copy
    state, raw = snap
    self._presets, self._field_bcs, self._instances = copy.deepcopy(state)
    if raw is None:
        try:
            self._path.unlink()
        except FileNotFoundError:
            pass
        return
    tmp = self._path.with_name(self._path.name + '.restore.tmp')
    with open(tmp, 'wb') as f:
        f.write(raw)
    os.replace(tmp, self._path)


def _set_binding_status(self, bcid, field: str, **status) -> bool:
    """Update a live binding record in place (compile_ok, compile_checked_sha256, forced)."""
    inst = self._instances.get(str(bcid)) or {}
    rec = (inst.get(BINDINGS_KEY) or {}).get(field)
    if rec is None:
        return False
    rec.update(status)
    return True


CustomBCModel.to_json = _to_json
CustomBCModel.snapshot = _snapshot
CustomBCModel.restore = _restore
CustomBCModel.set_binding_status = _set_binding_status


# The expression-delete reference slot ('bc_binding') lives with the binding planner.
try:
    from foamflow.openfoam.boundary_conditions import boundary_expression_binding as _bxb  # noqa: F401
except Exception:  # noqa: BLE001 -- planning unavailable must not break the custom-BC store
    logger.debug("boundary-expression binding planner unavailable", exc_info=True)


# FA-RG4-5: presets mined from tutorials/legacy carry allowed_solver_modules [legacy], a
# solver no FoamFlow case can select, so they were always shown as disabled buttons.
# Only presets that can work are offered.
_picker_presets_before_legacy = picker_presets


def _is_legacy_only(preset) -> bool:
    allowed = (preset or {}).get('allowed_solver_modules', []) or []
    return bool(allowed) and all(m == 'legacy' for m in allowed)


def picker_presets(model, **kwargs):  # noqa: F811
    return [(name, state, reason)
            for name, state, reason in _picker_presets_before_legacy(model, **kwargs)
            if not _is_legacy_only(model.get_preset(name))]


picker_presets.__wrapped__ = _picker_presets_before_legacy
