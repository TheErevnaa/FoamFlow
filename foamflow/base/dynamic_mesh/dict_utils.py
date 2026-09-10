#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Shared dict-text serialization helpers for dynamic mesh model classes.

Both `dynamic_mesh.py` and `topo_changer.py` (and future model additions)
use identical round-trip logic.  Centralising here eliminates copy-paste
duplication and provides a single place to extend parsing (e.g. native OpenFOAM
dict syntax) in the future.
"""
from __future__ import annotations

import json

import yaml


def load_dict_text(text, fallback=None):
    """Parse a JSON or YAML string into a dict.

    Returns a copy of *fallback* merged with the parsed result.
    Falls back gracefully on empty or unparseable input.
    """
    if not text or not text.strip():
        return dict(fallback or {})
    try:
        data = json.loads(text)
    except Exception:
        data = yaml.safe_load(text) or {}
    if not isinstance(data, dict):
        return dict(fallback or {})
    result = dict(fallback or {})
    result.update(data)
    return result


def dump_dict_text(data):
    """Serialise a dict to a compact JSON string suitable for XML storage."""
    if not data:
        return ''
    return json.dumps(data, sort_keys=True)
