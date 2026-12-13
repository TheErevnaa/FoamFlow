#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""Bundled, read-only Custom Boundary Preset library (WS-H0).

Loads the tutorial-mined presets from
``resources/configurations/tutorial_presets.yaml`` (produced by
``mine_tutorial_presets``). These are ``provenance = tutorial`` recipes — the
promotion corpus for the normal picker (decision D11). The library is read-only
and process-cached; project-owned (user) presets live in ``CustomBCModel`` and
take precedence on name collisions.
"""

import logging
import threading

import re
import yaml

from resources import resource

logger = logging.getLogger(__name__)

_RESOURCE = 'configurations/tutorial_presets.yaml'

_lock = threading.Lock()
_presets = None     # dict[name, preset_dict]


def _load():
    global _presets
    if _presets is not None:
        return
    with _lock:
        if _presets is not None:
            return
        presets = {}
        try:
            path = resource.file(_RESOURCE)
            with open(path, 'r', encoding='utf-8') as f:
                data = yaml.safe_load(f) or {}
            presets = _applicable(data.get('presets', {}) or {})
            # FA-RG4-3: never offer a recipe that needs the tutorial's own data.
            from foamflow.openfoam.v13.mine_tutorial_presets import needs_external_data
            presets = {n: p for n, p in presets.items()
                       if not needs_external_data((p or {}).get('field_bcs'))}
        except Exception:
            logger.exception('Failed to load tutorial preset library from %s', _RESOURCE)
            presets = {}
        _presets = presets


# FA-RL2-5: these patchFields are mappedPatchBase types; v13
# mappedPatchBaseBaseTemplates.C:41-50 is fatal on a patch that is not mapped.
_MAPPED_ONLY_TYPES = ('semiPermeableBaffle', 'specieTransfer')


def _applicable(presets: dict) -> dict:
    """FA-RL2-1 / FA-RL2-5: drop presets whose values are tutorial-mesh lists
    (`nonuniform`, or binary bytes the miner copied), which fit no other mesh,
    and restrict membrane presets to mapped walls."""
    out = {}
    for name, preset in presets.items():
        bcs = (preset or {}).get('field_bcs', {}) or {}
        text = ' '.join(str(v) for v in bcs.values())
        if 'nonuniform' in text or not text.isascii():
            continue
        # FA-RL2-2: `internal` is valid only on an internal patch
        # (internalFvPatchField.C:52-62); a preset cannot know the patch type.
        # FA-RL2-3: an #include names a case file FoamFlow does not write (the
        # shaft preset's constant/rotatingZoneProperties); the native rotating
        # wall velocity condition covers it.
        if re.search(r'\btype\s+internal\s*;', text) or '#include' in text:
            continue
        if any(t in text for t in _MAPPED_ONLY_TYPES):
            preset = dict(preset, allowed_geometry=['mappedWall'])
        out[name] = preset
    return out


def library_presets() -> dict:
    """Return {name: preset_dict} of all bundled (tutorial) presets."""
    _load()
    return dict(_presets)


def get(name: str):
    """Return a single bundled preset by name, or None."""
    _load()
    preset = _presets.get(name)
    return dict(preset) if preset is not None else None
