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

ICON_VARIANTS = ('dark', 'white')


@dataclass(frozen=True)
class TokenSet:
    name: str
    iconVariant: str
    colors: Dict[str, str] = field(default_factory=dict)

    def color(self, key: str) -> str:
        try:
            return self.colors[key]
        except KeyError:
            raise KeyError(f'Unknown color token: {key!r}')

    @classmethod
    def load(cls, name: str) -> 'TokenSet':
        path = resource.file(f'theme/{name}.json')
        with open(path, encoding='utf-8') as f:
            data = json.load(f)

        colors = data.get('color', {})
        missing = [k for k in COLOR_KEYS if k not in colors]
        if missing:
            raise ValueError(f'Theme {name!r} missing color tokens: {missing}')
        unknown = [k for k in colors if k not in COLOR_KEYS]
        if unknown:
            raise ValueError(f'Theme {name!r} has unknown color tokens: {unknown}')

        iconVariant = data.get('icon.variant')
        if iconVariant not in ICON_VARIANTS:
            raise ValueError(f'Theme {name!r} icon.variant must be one of {ICON_VARIANTS}')

        return cls(name=data.get('name', name), iconVariant=iconVariant, colors=dict(colors))
