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
            presets = data.get('presets', {}) or {}
        except Exception:
            logger.exception('Failed to load tutorial preset library from %s', _RESOURCE)
            presets = {}
        _presets = presets


def library_presets() -> dict:
    """Return {name: preset_dict} of all bundled (tutorial) presets."""
    _load()
    return dict(_presets)


def get(name: str):
    """Return a single bundled preset by name, or None."""
    _load()
    preset = _presets.get(name)
    return dict(preset) if preset is not None else None
