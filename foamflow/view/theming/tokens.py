#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""Design-token model for FoamFlow theming.

A token is a semantic name (e.g. ``color.accent``), not a raw color. Each theme
ships one value per token in ``resources/theme/<name>.json``. Widgets and the QSS
template reference tokens, never literals, so light/dark is a single switch.
"""

import json
from dataclasses import dataclass, field
from typing import Dict

from resources import resource

# Canonical token keys. A token set missing any of these — or carrying an
# unknown one — fails loudly at load instead of producing a half-styled UI.
COLOR_KEYS = (
    'bg.base', 'bg.elevated', 'bg.input', 'bg.hover',
    'border', 'border.focus',
    'text.primary', 'text.muted', 'text.disabled',
    'accent', 'accent.hover', 'accent.text',
    'status.success.text', 'status.warning.text', 'status.danger.text', 'status.muted.text',
    'selection.bg', 'selection.text',
    'viewport.top', 'viewport.bottom',
    'chart.bg', 'chart.fg', 'chart.grid',
)

# WP-41: tokens for the viewport-first shell regions (values from the mockup's
# light/dark palettes). Shell and Results code read these through themeManager.
REGION_COLOR_KEYS = (
    'text.secondary', 'bg.elevated2', 'border.subtle', 'focus.ring',
    'outline.bg', 'rail.bg', 'ribbon.bg',            # outline / rail / ribbon
    'sheet.bg', 'sheet.scrim',                       # settings sheet
    'toolbar.bg', 'toolbar.border',                  # TB-TOP / TB-RIGHT / TB-BOT
    'toolbox.bg',
    'output.bg', 'chip.bg', 'chip.border',           # output area and chips
    'list.bg', 'list.row.hover', 'legend.bg',        # display list, legend
    'card.bg', 'card.border', 'viewer.bg',           # chart cards / viewer
    'toast.bg', 'toast.text', 'toast.border',
    'status.bg', 'status.ok', 'status.warn', 'status.err',
    # UI2 A1: text on a chip, and tinted (not solid) status fills for table
    # cells, invalid fields and info boxes; each reads with text.primary on top.
    'chip.fg',
    'status.success.bg', 'status.warning.bg', 'status.danger.bg', 'status.muted.bg',
)
ALL_COLOR_KEYS = COLOR_KEYS + REGION_COLOR_KEYS

# LOOK-01: the non-colour scale. Values are QSS lengths ('6px', '9pt') or a
# weight ('600'); the QSS template reads them as {{radius.md}} and so on.
# Both themes carry the same values today, but they live with the colours so
# one file describes a theme.
METRIC_KEYS = (
    'radius.xs', 'radius.sm', 'radius.md', 'radius.lg',
    'space.xs', 'space.sm', 'space.md', 'space.lg',
    'font.size.base', 'font.size.sm', 'font.size.xs',
    'font.weight.semibold',
    'font.family.mono',
)

ICON_VARIANTS = ('dark', 'white')


@dataclass(frozen=True)
class TokenSet:
    name: str
    iconVariant: str
    colors: Dict[str, str] = field(default_factory=dict)
    metrics: Dict[str, str] = field(default_factory=dict)

    def color(self, key: str) -> str:
        try:
            return self.colors[key]
        except KeyError:
            raise KeyError(f'Unknown color token: {key!r}')

    def metric(self, key: str) -> str:
        try:
            return self.metrics[key]
        except KeyError:
            raise KeyError(f'Unknown metric token: {key!r}')

    @classmethod
    def load(cls, name: str) -> 'TokenSet':
        path = resource.file(f'theme/{name}.json')
        with open(path, encoding='utf-8') as f:
            data = json.load(f)

        colors = data.get('color', {})
        missing = [k for k in ALL_COLOR_KEYS if k not in colors]
        if missing:
            raise ValueError(f'Theme {name!r} missing color tokens: {missing}')
        unknown = [k for k in colors if k not in ALL_COLOR_KEYS]
        if unknown:
            raise ValueError(f'Theme {name!r} has unknown color tokens: {unknown}')

        metrics = data.get('metric', {})
        missing = [k for k in METRIC_KEYS if k not in metrics]
        if missing:
            raise ValueError(f'Theme {name!r} missing metric tokens: {missing}')
        unknown = [k for k in metrics if k not in METRIC_KEYS]
        if unknown:
            raise ValueError(f'Theme {name!r} has unknown metric tokens: {unknown}')

        iconVariant = data.get('icon.variant')
        if iconVariant not in ICON_VARIANTS:
            raise ValueError(f'Theme {name!r} icon.variant must be one of {ICON_VARIANTS}')

        return cls(name=data.get('name', name), iconVariant=iconVariant, colors=dict(colors),
                   metrics=dict(metrics))
