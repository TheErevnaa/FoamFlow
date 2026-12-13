#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Layout state and persistence of the viewport-first shell (WP-10).

`LayoutState` holds every key of `interfaces.LAYOUT_STATE_FIELDS`. The preset
table ports the mockup's `PRE` and `OUT0`; `applyPreset` ports its
`applyPreset` with the per-layout sizes of plan section 0.3.1 (D-1).

This module imports no Qt. Only `load`/`save` touch `AppSettings`, lazily.
"""
from __future__ import annotations

import copy
import logging
from dataclasses import dataclass, field
from typing import Any, Mapping, Optional

from foamflow.view.shell.interfaces import (
    DOCK_CONSOLE, DOCK_RESIDUALS, EDGES, FLOAT_OUTPUT_H, FLOAT_OUTPUT_W,
    LAYOUT_SCHEMA, LAYOUT_STATE_FIELDS, NAV_MODES, OUT_MODES, OUT_PLACES,
    OUTLINE_TREE_W, OUTPUT_DOCK_NAMES, PER_LAYOUT_SIZE_KEYS, PRESET_KEPT_KEYS,
    PRESETS, RIGHT_OUTPUT_W, SHEET_MODES, SHEET_SIDES, TOOL_MODES)

logger = logging.getLogger(__name__)

# D-2: the first-launch default is Setup (flipped at the programme close, after
# the M1-M4 gates). An existing user with saved splitter sizes stays Classic,
# and Classic stays the fallback for a corrupt or unknown saved layout (R3).
FIRST_LAUNCH_PRESET = 'setup'

# 2026-10-19, the user: "the modern ui be the standard preset and classic be an
# option". Setup is also what an existing user, a corrupt saved layout and a
# Classic saved before this change open in; Classic stays under View > Layout
# and, once chosen again, is kept (the saved dict then carries MODERN_KEY).
STANDARD_PRESET = 'setup'
MODERN_KEY = 'modernStandard'

PIN_KEYS = ('top', 'bot', 'right', 'disp')
RES_TREES = ('proposed', 'today')

NOTE_FIRST_LAUNCH = ('Layout: Setup. To get the previous arrangement choose '
                     'View > Layout > Classic.')
NOTE_FALLBACK = ('The saved window layout could not be read, so the Setup '
                 'layout is shown. Choose another one under View > Layout.')
NOTE_MODERN = ('Layout: Setup is now the standard layout. Classic is still '
               'available under View > Layout.')

_pendingNote: Optional[str] = None


# ---------------------------------------------------------------------------
# Preset table (mockup PRE / OUT0)
# ---------------------------------------------------------------------------

# Mockup OUT0 minus the sizes, which live in standardSizes (plan 0.3.1).
_OUT0 = {
    'outPlace': 'bottom',
    'paneA': DOCK_CONSOLE,
    'paneB': DOCK_RESIDUALS,
}

#: PKG-01: one fixed side-panel width for every layout and window size; the
#: user can still drag it and the dragged width is remembered per layout.
SHEET_STANDARD_W = 420

# Per-preset standard sheet width (sw) and band height (ch).
_STANDARD_SW = {'classic': SHEET_STANDARD_W, 'setup': SHEET_STANDARD_W,
                'run': SHEET_STANDARD_W, 'results': SHEET_STANDARD_W,
                'focus': SHEET_STANDARD_W}
_STANDARD_CH = {'classic': 190, 'setup': 190, 'run': 330, 'results': 230, 'focus': 230}

# Everything a preset sets besides the size keys. `con` is the bool of
# interfaces.py: the mockup's 'band'/'classic' -> True, 'min' -> False; the
# mockup's con:'classic' becomes outMode 'classic' (tabs beside Mesh, today).
_PRESET_KEYS = {
    'classic': dict(nav='tree', sheet='docked', side='left', con=True,
                    shown={'top': True, 'bot': False, 'right': False},
                    pins={'top': True, 'bot': True, 'right': True, 'disp': False},
                    split=1, dispPin=False, outMode='classic',
                    tbMode='edges', tbCol=False),
    'setup': dict(nav='tree', sheet='docked', side='left', con=True,
                  shown={'top': True, 'bot': True, 'right': True},
                  pins={'top': True, 'bot': False, 'right': False, 'disp': False},
                  split=1, dispPin=False, outMode='tabs',
                  tbMode='edges', tbCol=False),
    'run': dict(nav='rail', sheet='docked', side='left', con=True,
                shown={'top': True, 'bot': True, 'right': True},
                pins={'top': True, 'bot': False, 'right': False, 'disp': False},
                split=1, dispPin=False, outMode='split',
                tbMode='edges', tbCol=False),
    'results': dict(nav='rail', sheet='float', side='left', con=False,
                    shown={'top': True, 'bot': True, 'right': True},
                    pins={'top': False, 'bot': False, 'right': False, 'disp': False},
                    split=1, dispPin=False, outMode='tiles',
                    tbMode='float', tbCol=False),
    'focus': dict(nav='hidden', sheet='min', side='left', con=False,
                  shown={'top': True, 'bot': True, 'right': True},
                  pins={'top': False, 'bot': False, 'right': False, 'disp': False},
                  split=1, dispPin=False, outMode='tabs',
                  tbMode='float', tbCol=True),
}

# Non-preset defaults (mockup BASE).
_BASE = dict(autoSwitch=True, autoOpen=True, legend=True, triad=True,
             cube=False, showClear=False, newMarks=True, resTree='proposed',
             conTab=DOCK_CONSOLE, tbPos=[12, 12], legendPos=None,
             cfx=40, cfy=40)


#: mockup OUT0: the Console pane takes 42 % of a split output area
SPLIT_RATIO = 0.42
#: the Console's share in Tiles (mockup: 36 %; output_host.TILES_RATIO)
TILES_RATIO = 0.36


def standardSizes(name: str, windowWidth: int = 1920) -> dict:
    """The standard sizes of layout `name` (plan 0.3.1). Keys are
    PER_LAYOUT_SIZE_KEYS. The sheet is SHEET_STANDARD_W at every window size."""
    if name not in PRESETS:
        raise KeyError(name)
    sw = _STANDARD_SW[name]
    return {'navW': OUTLINE_TREE_W, 'sw': sw, 'sfh': 0, 'ch': _STANDARD_CH[name],
            'cw': RIGHT_OUTPUT_W, 'cfw': FLOAT_OUTPUT_W, 'cfh': FLOAT_OUTPUT_H,
            'ratio': SPLIT_RATIO, 'tratio': TILES_RATIO}


# ---------------------------------------------------------------------------
# LayoutState
# ---------------------------------------------------------------------------

@dataclass
class LayoutState:
    schema: int = LAYOUT_SCHEMA
    preset: str = 'classic'
    mod: bool = False
    nav: str = 'tree'
    navW: int = OUTLINE_TREE_W
    sheet: str = 'docked'
    side: str = 'left'
    sw: int = SHEET_STANDARD_W
    sfh: int = 0          # floating sheet height; 0 = automatic (S-02, F-01)
    con: bool = True
    ch: int = 190
    cw: int = RIGHT_OUTPUT_W
    cfw: int = FLOAT_OUTPUT_W
    cfh: int = FLOAT_OUTPUT_H
    cfx: int = 40
    cfy: int = 40
    outMode: str = 'classic'
    outPlace: str = 'bottom'
    shown: dict = field(default_factory=lambda: {'top': True, 'bot': False, 'right': False})
    pins: dict = field(default_factory=lambda: {'top': True, 'bot': True, 'right': True, 'disp': False})
    split: int = 1
    dispPin: bool = False
    tbMode: str = 'edges'
    tbCol: bool = False
    tbPos: list = field(default_factory=lambda: [12, 12])
    legendPos: Optional[list] = None
    autoSwitch: bool = True
    autoOpen: bool = True
    legend: bool = True
    triad: bool = True
    cube: bool = False
    showClear: bool = False
    newMarks: bool = True
    resTree: str = 'proposed'
    conTab: str = DOCK_CONSOLE
    paneA: str = DOCK_CONSOLE
    paneB: str = DOCK_RESIDUALS
    ratio: float = SPLIT_RATIO
    tratio: float = TILES_RATIO     # the Console's share in Tiles (S-05)
    sizes: dict = field(default_factory=dict)
    focusSnapshot: Optional[dict] = None
    # Not persisted.
    fellBack: bool = False
    windowWidth: int = 1920
    #: F-01: the height the current page needs in a floating sheet (header and
    #: page), measured by the controller; 0 = not known (full height)
    sheetContentH: int = 0

    def copy(self) -> 'LayoutState':
        return copy.deepcopy(self)

    def toDict(self) -> dict:
        return {name: copy.deepcopy(getattr(self, name)) for name in LAYOUT_STATE_FIELDS}

    @classmethod
    def fromDict(cls, d: Any, windowWidth: int = 1920) -> 'LayoutState':
        """Unknown keys are ignored. A missing, corrupt or newer-schema dict
        yields the standard (Setup) state with `fellBack=True` (R3)."""
        global _pendingNote
        state = _parse(d, windowWidth)
        if state is None:
            state = presetState(STANDARD_PRESET, windowWidth)
            state.fellBack = True
            _pendingNote = NOTE_FALLBACK
        return state

    def set(self, key: str, value: Any) -> None:
        if key not in LAYOUT_STATE_FIELDS:
            raise KeyError(key)
        setattr(self, key, value)
        if key != 'mod':
            self.mod = True

    def sizesFor(self, preset: str) -> dict:
        """The sizes layout `preset` opens with: the user's stored sizes when
        customised, else the standard sizes. Always all PER_LAYOUT_SIZE_KEYS."""
        out = standardSizes(preset, self.windowWidth)
        stored = self.sizes.get(preset)
        if isinstance(stored, Mapping):
            for key in PER_LAYOUT_SIZE_KEYS:
                if key in stored:
                    out[key] = stored[key]
        return out


# ---------------------------------------------------------------------------
# Parsing
# ---------------------------------------------------------------------------

def _isInt(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _isNum(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _okSize(key, v) -> bool:
    if key in ('ratio', 'tratio'):
        return _isNum(v) and 0 < v < 1
    return _isInt(v) and v >= 0


def _okPair(v) -> bool:
    return isinstance(v, (list, tuple)) and len(v) == 2 and all(_isInt(x) for x in v)


def _okBoolDict(v, keys) -> bool:
    return isinstance(v, Mapping) and all(isinstance(v.get(k, False), bool) for k in keys)


def _parse(d: Any, windowWidth: int) -> Optional[LayoutState]:
    """A LayoutState from a persisted dict, or None when it is unusable."""
    if not isinstance(d, Mapping):
        return None
    schema = d.get('schema')
    if not _isInt(schema) or schema < 1 or schema > LAYOUT_SCHEMA:
        return None
    name = d.get('preset')
    if name not in PRESETS:
        return None
    state = presetState(name, windowWidth)
    checks = {
        'mod': lambda v: isinstance(v, bool),
        'nav': lambda v: v in NAV_MODES and v != 'ribbon',   # a saved ribbon: the option is gone
        'sheet': lambda v: v in SHEET_MODES,
        'side': lambda v: v in SHEET_SIDES,
        'con': lambda v: isinstance(v, bool),
        'cfx': _isInt, 'cfy': _isInt,
        'outMode': lambda v: v in OUT_MODES,
        'outPlace': lambda v: v in OUT_PLACES,
        'split': lambda v: v in (1, 2, 4) and _isInt(v),
        'dispPin': lambda v: isinstance(v, bool),
        'tbMode': lambda v: v in TOOL_MODES,
        'tbCol': lambda v: isinstance(v, bool),
        'tbPos': _okPair,
        'legendPos': lambda v: v is None or _okPair(v),
        'autoSwitch': lambda v: isinstance(v, bool),
        'autoOpen': lambda v: isinstance(v, bool),
        'legend': lambda v: isinstance(v, bool),
        'triad': lambda v: isinstance(v, bool),
        'cube': lambda v: isinstance(v, bool),
        'showClear': lambda v: isinstance(v, bool),
        'newMarks': lambda v: isinstance(v, bool),
        'resTree': lambda v: v in RES_TREES,
        'conTab': lambda v: isinstance(v, str) and bool(v),
        'paneA': lambda v: v in OUTPUT_DOCK_NAMES or (isinstance(v, str) and bool(v)),
        'paneB': lambda v: isinstance(v, str) and bool(v),
        'shown': lambda v: _okBoolDict(v, EDGES),
        'pins': lambda v: _okBoolDict(v, PIN_KEYS),
    }
    for key in PER_LAYOUT_SIZE_KEYS:
        checks[key] = (lambda k: lambda v: _okSize(k, v))(key)
    for key, ok in checks.items():
        if key not in d:
            continue
        value = d[key]
        if not ok(value):
            return None
        if key in ('shown', 'pins'):
            merged = dict(getattr(state, key))
            merged.update({k: value[k] for k in merged if k in value})
            value = merged
        elif key in ('tbPos', 'legendPos') and value is not None:
            value = [int(value[0]), int(value[1])]
        elif key in ('ratio', 'tratio'):
            value = float(value)
        setattr(state, key, copy.deepcopy(value))
    state.preset = name
    state.schema = LAYOUT_SCHEMA

    sizes = d.get('sizes', {})
    if not isinstance(sizes, Mapping):
        return None
    parsed = {}
    for pname, entry in sizes.items():
        if pname not in PRESETS:
            continue                      # unknown layout name: ignored
        if not isinstance(entry, Mapping):
            return None
        row = {}
        for key in PER_LAYOUT_SIZE_KEYS:
            if key in entry:
                if not _okSize(key, entry[key]):
                    return None
                row[key] = float(entry[key]) if key in ('ratio', 'tratio') else entry[key]
        parsed[pname] = row
    state.sizes = parsed

    snap = d.get('focusSnapshot')
    if snap is not None:
        inner = dict(snap) if isinstance(snap, Mapping) else None
        if inner is not None:
            inner['focusSnapshot'] = None
        snapState = _parse(inner, windowWidth) if inner is not None else None
        state.focusSnapshot = snapState.toDict() if snapState is not None else None
    return state


# ---------------------------------------------------------------------------
# Presets
# ---------------------------------------------------------------------------

def presetState(name: str, windowWidth: int = 1920) -> LayoutState:
    """A complete state for preset `name` at its standard sizes."""
    if name not in PRESETS:
        raise KeyError(name)
    state = LayoutState(preset=name, windowWidth=windowWidth)
    for key, value in _BASE.items():
        setattr(state, key, copy.deepcopy(value))
    for key, value in _OUT0.items():
        setattr(state, key, value)
    for key, value in _PRESET_KEYS[name].items():
        setattr(state, key, copy.deepcopy(value))
    for key, value in standardSizes(name, windowWidth).items():
        setattr(state, key, value)
    state.mod = False
    return state


def _currentSizes(state: LayoutState) -> dict:
    return {key: getattr(state, key) for key in PER_LAYOUT_SIZE_KEYS}


def rememberSizes(state: LayoutState) -> LayoutState:
    """New state whose `sizes[state.preset]` holds the current size keys."""
    new = state.copy()
    new.sizes[new.preset] = _currentSizes(new)
    return new


def applyPreset(state: LayoutState, name: str) -> LayoutState:
    """Port of the mockup's applyPreset, with per-layout sizes. Returns a new
    state: the preset's keys replace the old ones, `PRESET_KEPT_KEYS` and the
    non-preset options (legend, triad, ...) survive, the sizes are the user's
    stored sizes for `name` or the standard ones, and `mod` is False.

    The sizes the user had in the layout being left are remembered here when
    they differ from what that layout would open with, so a caller that forgot
    `rememberSizes` still loses nothing."""
    if name not in PRESETS:
        raise KeyError(name)
    new = state.copy()
    if state.preset in PRESETS and _currentSizes(state) != state.sizesFor(state.preset):
        new.sizes[state.preset] = _currentSizes(state)
    fresh = presetState(name, state.windowWidth)
    kept = {key: getattr(state, key) for key in PRESET_KEPT_KEYS}
    for key in _PRESET_KEYS[name]:
        setattr(new, key, copy.deepcopy(getattr(fresh, key)))
    for key, value in new.sizesFor(name).items():
        setattr(new, key, value)
    for key, value in kept.items():
        setattr(new, key, copy.deepcopy(value))
    new.preset = name
    new.mod = False
    return new


def resetSizes(state: LayoutState, name: Optional[str] = None) -> LayoutState:
    """Forget the customised sizes of layout `name` (default: the current one).
    When `name` is the current layout, its size keys also return to standard."""
    name = name or state.preset
    if name not in PRESETS:
        raise KeyError(name)
    new = state.copy()
    new.sizes.pop(name, None)
    if name == new.preset:
        for key, value in standardSizes(name, new.windowWidth).items():
            setattr(new, key, value)
    return new


def enterFocus(state: LayoutState) -> LayoutState:
    """F11: store the full state in `focusSnapshot`, then apply 'focus'.

    Already in Focus: nothing to do. A snapshot left over from a Focus the
    user left by choosing another layout is stale (T3-24): it is replaced."""
    if state.focusSnapshot is not None and state.preset == 'focus':
        return state.copy()
    snapshot = state.toDict()
    snapshot['focusSnapshot'] = None
    new = applyPreset(state, 'focus')
    new.focusSnapshot = snapshot
    return new


def leaveFocus(state: LayoutState) -> LayoutState:
    """Leave F11: the state before it, restored exactly (D-9)."""
    if state.focusSnapshot is None:
        return state.copy()
    restored = _parse(state.focusSnapshot, state.windowWidth)
    if restored is None:                      # a snapshot we cannot read
        restored = applyPreset(state, STANDARD_PRESET)
    restored.focusSnapshot = None
    restored.fellBack = state.fellBack
    return restored


# ---------------------------------------------------------------------------
# Persistence
# ---------------------------------------------------------------------------

def migrateFromSplitter(sizes) -> dict:
    """`shell_splitter_sizes_v1` ([navigator, sheet, region C]) -> the Classic
    entry of `sizes`. Values below the snap points are kept as they are: the
    WP-11 solver lays a request under its snap point out as minimised, so they
    mean "minimised", not "clamp up". Anything but three positive ints gives {}.
    """
    try:
        values = list(sizes or ())
    except TypeError:
        return {}
    if len(values) != 3 or not all(_isInt(v) and v > 0 for v in values):
        return {}
    return {'navW': values[0], 'sw': values[1]}


def fallbackNote() -> Optional[str]:
    """The one-time status-bar note (D-2 first launch, or R3 fallback). Returns
    the text once, then None."""
    global _pendingNote
    text, _pendingNote = _pendingNote, None
    return text


def load(windowWidth: int = 1920) -> LayoutState:
    global _pendingNote
    try:
        from foamflow.coredb.app_settings import AppSettings
        raw = AppSettings.getViewportLayout()
        legacy = AppSettings.getShellSplitterSizes() if raw is None else []
    except Exception:                         # settings not set up (tests, tools)
        logger.exception('viewport layout could not be read')
        raw, legacy = None, []
    if raw is not None:
        state = LayoutState.fromDict(raw, windowWidth)
        state.windowWidth = windowWidth
        if (state.preset == 'classic' and not state.fellBack and isinstance(raw, dict)
                and not raw.get(MODERN_KEY)):
            # a Classic saved before Setup became the standard: once, Setup
            state = applyPreset(state, STANDARD_PRESET)
            _pendingNote = NOTE_MODERN
        return state
    migrated = migrateFromSplitter(legacy)
    if migrated:
        # An existing user: the standard layout; their splitter widths are
        # kept as the Classic sizes for when they choose Classic.
        state = presetState(STANDARD_PRESET, windowWidth)
        row = standardSizes('classic', windowWidth)
        row.update(migrated)
        state.sizes['classic'] = row
        _pendingNote = NOTE_MODERN
        return state
    state = presetState(FIRST_LAUNCH_PRESET, windowWidth)
    if FIRST_LAUNCH_PRESET == 'setup':
        _pendingNote = NOTE_FIRST_LAUNCH
    return state


def save(state: LayoutState) -> None:
    """Write the layout and its preset name in one settings-file write (T3-38),
    in the form `AppSettings.setViewportLayout` / `setViewportLayoutPreset` use."""
    try:
        import json
        from foamflow.coredb.app_settings import AppSettings, SettingKey
        settings = AppSettings._load()
        settings[SettingKey.VIEWPORT_LAYOUT.value] = json.dumps(
            dict(state.toDict(), **{MODERN_KEY: 1}), sort_keys=True)
        settings[SettingKey.VIEWPORT_LAYOUT_PRESET.value] = str(state.preset or '')
        AppSettings._save(settings)
    except Exception:
        logger.exception('viewport layout could not be saved')
