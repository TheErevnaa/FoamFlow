#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Case report: the ticked graphics, scenes and charts, drawn when the report is built
(R11.26, RG-125).

Until now a ticked item reached the report only as an image file written earlier, so of
the items ticked in Images only the saved files (and the saved plots) went in.  Each
ticked graphic and scene is now put on the canvas as Images > Export does it, captured
with Images' own "Report" preset (white paper, tight crop) into ``<report folder>/figures``,
and the view that was shown comes back afterwards.  An item that cannot be drawn is named
with its reason; the others still go in.
"""
from __future__ import annotations

import logging
import re
from pathlib import Path

logger = logging.getLogger(__name__)

_UUID = re.compile(r'\b[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\b', re.IGNORECASE)
_UNSAFE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def plain(text, names=None) -> str:
    """``text`` with an internal id replaced by the item's name (or left out)."""
    names = {str(k).lower(): v for k, v in (names or {}).items()}
    out = _UUID.sub(lambda m: names.get(m.group(0).lower(), ''), str(text))
    return re.sub(r'\s{2,}', ' ', out).strip(' ,:')


def fileName(name: str, taken: set) -> str:
    stem = _UNSAFE.sub('_', str(name or '')).strip(' .') or 'view'
    out, n = stem, 2
    while out.lower() in taken:
        out, n = f'{stem}_{n}', n + 1
    taken.add(out.lower())
    return out + '.png'


def reportSpec(path, view):
    from foamflow.view.results.workspace import images_page as ip
    settings = ip.ExportSettings()
    settings.applyPreset('report')
    settings.after, settings.exists = [], 'overwrite'
    return ip.buildSpec(settings, str(path), view)


async def drawViews(provider, items, folder, progress=None, exportFn=None) -> tuple:
    """``([{caption, path, item}], ['name: reason'])`` of the ticked ``items`` (Images-page
    items that are a graphic, a scene or a monitor chart), drawn through ``provider``."""
    from foamflow.base.render import image_export
    from foamflow.view.results.workspace import images_page as ip
    export = exportFn or image_export.export
    drawn, errors, taken = [], [], set()
    if not items:
        return drawn, errors
    target = Path(folder)
    try:
        target.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        return drawn, [f'{folder}: {exc.strerror or exc}']
    if provider is None:
        return drawn, [f'{item.name}: the 3D view is not open' for item in items]
    held = provider.__dict__.get('cameraMode')
    provider.cameraMode = 'own'
    try:
        for index, item in enumerate(items, 1):
            if progress is not None:
                progress(index, len(items), item.name)
            try:
                if item.kind in (ip.KIND_GFX, ip.KIND_SCENE):
                    provider.prepare(item)
                    if hasattr(provider, 'settle'):
                        await provider.settle()
                source = provider.source(item)
                if source is None:
                    raise RuntimeError('there is nothing to draw')
                path = target / fileName(item.name, taken)
                export(reportSpec(path, provider.viewSize()), source)
                if not path.is_file():
                    raise RuntimeError('no picture was written')
                drawn.append({'caption': item.name, 'path': str(path), 'item': item.id})
            except Exception as exc:    # noqa: BLE001 - told in the status line, the rest goes on
                logger.exception('case report: %s was not drawn', item.name)
                errors.append(f'{item.name}: {plain(exc)}')
    finally:
        if hasattr(provider, 'finishExport'):
            provider.finishExport()
        if held is None:
            provider.__dict__.pop('cameraMode', None)
        else:
            provider.cameraMode = held
    return drawn, errors


def inTickedOrder(items, refs, plotIdOf) -> list:
    """``refs`` (saved files, drawn plots and views) in the order the items are ticked."""
    place = {}
    for i, item in enumerate(items):
        place.setdefault(str(item.id), i)
        place.setdefault(plotIdOf(item), i)
        if getattr(item, 'path', None):
            place.setdefault(str(item.path), i)

    def key(ref):
        get = ref.get if isinstance(ref, dict) else lambda k, d=None: getattr(ref, k, d)
        return next((place[str(v)] for v in (get('item'), get('plot'), get('path')) if str(v) in place), len(place))
    return sorted(refs, key=key)
