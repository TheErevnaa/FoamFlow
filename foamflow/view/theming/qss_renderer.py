#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""Render a ``{{token}}`` QSS template against a TokenSet.

Strict substitution: an unknown ``{{...}}`` placeholder raises rather than
silently producing a broken stylesheet.

``{{glyph.chevronUp}}`` / ``{{glyph.chevronDown}}`` / ``{{glyph.chevronRight}}`` are paths to small chevron
SVGs drawn in the theme's ``text.secondary`` colour, for rules that need an
image such as the spin-box, combo-box and tree-branch arrows.

``{{radius.md}}``, ``{{font.size.sm}}`` and the other metric tokens (LOOK-01,
``tokens.METRIC_KEYS``) are substituted as written in the theme file.  The bundled icon sets cannot serve here:
both the ``ionicons`` and the ``ioniconsWhite`` chevrons are stroked black (the
app tints icons at run time, which a stylesheet ``url()`` cannot), so on the
dark theme they drew black arrows on a black button.
"""

import hashlib
import logging
import re
import tempfile
from pathlib import Path

from foamflow.view.theming.tokens import TokenSet

logger = logging.getLogger(__name__)

_PLACEHOLDER = re.compile(r'\{\{\s*([a-zA-Z0-9_.]+)\s*\}\}')

_CHEVRONS = {
    'chevronUp': '112 328 256 184 400 328',
    'chevronDown': '112 184 256 328 400 184',
    'chevronRight': '184 112 328 256 184 400',
}
_SVG = ('<svg xmlns="http://www.w3.org/2000/svg" width="512" height="512" viewBox="0 0 512 512">'
        '<polyline points="{points}" style="fill:none;stroke:{colour};stroke-linecap:round;'
        'stroke-linejoin:round;stroke-width:56px"/></svg>')


def glyphPath(name: str, colour: str) -> str:
    """A chevron SVG in ``colour``, written once to the temp folder; returns
    its path with forward slashes (what a QSS ``url()`` accepts)."""
    svg = _SVG.format(points=_CHEVRONS[name], colour=colour)
    digest = hashlib.sha1(svg.encode('utf-8')).hexdigest()[:10]
    folder = Path(tempfile.gettempdir()) / 'foamflow-glyphs'
    path = folder / f'{name}-{digest}.svg'
    if not path.is_file():
        try:
            folder.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix('.tmp')
            tmp.write_text(svg, encoding='utf-8')
            tmp.replace(path)
        except OSError:
            logger.debug('chevron glyph not written to %s', path, exc_info=True)
    return path.as_posix()


def render(template: str, tokens: TokenSet) -> str:
    def _sub(match: 're.Match') -> str:
        key = match.group(1)
        if key.startswith('color.'):
            return tokens.color(key[len('color.'):])
        if key in tokens.metrics:
            return tokens.metric(key)
        if key.startswith('glyph.') and key[len('glyph.'):] in _CHEVRONS:
            return glyphPath(key[len('glyph.'):], tokens.color('text.secondary'))
        raise KeyError(f'Unknown token placeholder in QSS template: {{{{{key}}}}}')

    return _PLACEHOLDER.sub(_sub, template)
