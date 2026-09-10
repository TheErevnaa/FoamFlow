#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""Render a ``{{token}}`` QSS template against a TokenSet.

Strict substitution: an unknown ``{{...}}`` placeholder raises rather than
silently producing a broken stylesheet.
"""

import re

from foamflow.view.theming.tokens import TokenSet

_PLACEHOLDER = re.compile(r'\{\{\s*([a-zA-Z0-9_.]+)\s*\}\}')


def render(template: str, tokens: TokenSet) -> str:
    def _sub(match: 're.Match') -> str:
        key = match.group(1)
        if key.startswith('color.'):
            return tokens.color(key[len('color.'):])
        raise KeyError(f'Unknown token placeholder in QSS template: {{{{{key}}}}}')

    return _PLACEHOLDER.sub(_sub, template)
