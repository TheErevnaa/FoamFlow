#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""P4 CMAP-20: a default colour map per field, remembered across projects.

The colour dialog's "Use as the default for <field>" writes the colour map
it shows (preset or two-colour scheme, reverse, control points) to
``<settings>/colormap_defaults.json`` keyed by the field's code name.  A
graphic picks the default up when it is created (``GraphicsDB.addVisualReport``)
and when its field changes to one with a default.  A graphic loaded from a
project keeps the colour map it was saved with.

The "field the default was applied for" marker is an attribute of the live
object (``_p4DefaultField``), never persisted: absent means "loaded, keep".
"""
from __future__ import annotations

import json
import logging
from pathlib import Path

from foamflow.base.render import colormap_options as O
from foamflow.core_utils.atomic_io import atomic_write_text

logger = logging.getLogger(__name__)

FILE_NAME = 'colormap_defaults.json'
MARKER = '_p4DefaultField'
#: GW.7 nsh: live attribute naming the colour fields a creator set explicitly
#: (subset of COLOUR_FIELDS); applyOnCreate keeps them (never persisted)
EXPLICIT_COLOURS = '_explicitColourFields'
COLOUR_FIELDS = ('scheme', 'useCustomColorScheme', 'customMinColor', 'customMaxColor', 'reverse', 'imported')
_path_override: Path | None = None   # tests


def settingsFile() -> Path | None:
    if _path_override is not None:
        return Path(_path_override)
    try:
        from foamflow.coredb.app_settings import AppSettings
        return AppSettings.settingsPath() / FILE_NAME
    except Exception:   # noqa: BLE001 - settings not set up (tests, API)
        return None


def _load() -> dict:
    path = settingsFile()
    if path is None or not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        logger.warning('colour-map defaults unreadable: %s', path, exc_info=True)
        return {}
    return data if isinstance(data, dict) else {}


def _store(data: dict) -> bool:
    path = settingsFile()
    if path is None:
        return False
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_text(path, json.dumps(data, indent=1, sort_keys=True))
    except OSError:
        logger.warning('colour-map defaults not written: %s', path, exc_info=True)
        return False
    return True


def fieldKey(field) -> str:
    return str(getattr(field, 'codeName', '') or field or '')


def defaults() -> dict:
    return _load()


def defaultFor(field) -> dict | None:
    entry = _load().get(fieldKey(field))
    return entry if isinstance(entry, dict) else None


def saveDefault(field, entry: dict) -> bool:
    key = fieldKey(field)
    if not key:
        return False
    data = _load()
    data[key] = dict(entry)
    return _store(data)


def clearDefault(field) -> bool:
    data = _load()
    if data.pop(fieldKey(field), None) is None:
        return False
    return _store(data)


def entryFrom(scheme, useCustomColorScheme: bool, minColor: str, maxColor: str,
              reverse: bool, imported: str = '', importedName: str = '') -> dict:
    """The stored shape of one field's default."""
    entry = {'scheme': getattr(scheme, 'value', scheme),
             'useCustomColorScheme': bool(useCustomColorScheme),
             'customMinColor': minColor, 'customMaxColor': maxColor,
             'reverse': bool(reverse)}
    if imported:
        entry['imported'] = imported
        entry['importedName'] = importedName or 'Custom'
    return entry


def entryOfGraphic(graphic) -> dict:
    options = graphic.renderOptions or {}
    return entryFrom(graphic.colorScheme, graphic.useCustomColorScheme,
                     graphic.customMinColor.name(), graphic.customMaxColor.name(),
                     O.getBool(options, O.REVERSE), options.get(O.IMPORTED, ''),
                     options.get(O.IMPORTED_NAME, ''))


def applyEntry(graphic, entry: dict, keep=()) -> bool:
    """Put a stored default on ``graphic`` (in memory; the caller persists).

    ``keep`` (GW.7 nsh, the "fill only unset" mode): the colour fields the caller
    set explicitly (:data:`COLOUR_FIELDS` names); they keep their value and the
    default fills only the others.  Empty (every other caller): the whole entry."""
    if not entry:
        return False
    keep = frozenset(keep or ())
    from foamflow.base.graphic.color_scheme import ColormapScheme
    if 'scheme' not in keep:
        try:
            graphic.colorScheme = ColormapScheme(entry.get('scheme', graphic.colorScheme.value))
        except ValueError:
            logger.debug('unknown default scheme %r', entry.get('scheme'))
    if 'useCustomColorScheme' not in keep:
        graphic.useCustomColorScheme = bool(entry.get('useCustomColorScheme', False))
    try:
        from foamflow.base.graphic.graphic import colorFromHex
        if entry.get('customMinColor') and 'customMinColor' not in keep:
            graphic.customMinColor = colorFromHex(entry['customMinColor'])
        if entry.get('customMaxColor') and 'customMaxColor' not in keep:
            graphic.customMaxColor = colorFromHex(entry['customMaxColor'])
    except ValueError:
        pass
    options = graphic.renderOptions
    if 'reverse' in keep:
        pass
    elif entry.get('reverse'):
        options[O.REVERSE] = 'true'
    else:
        options.pop(O.REVERSE, None)
    if 'imported' in keep:
        pass
    elif entry.get('imported'):
        options[O.IMPORTED] = entry['imported']
        options[O.IMPORTED_NAME] = entry.get('importedName', 'Custom')
    else:
        options.pop(O.IMPORTED, None)
        options.pop(O.IMPORTED_NAME, None)
    return True


def applyOnCreate(graphic) -> bool:
    """A new graphic: take its field's default (if any) and remember the field.
    A colour field the creator set explicitly (``graphic.<EXPLICIT_COLOURS>``,
    set by results_api GraphicsAPI.create from its spec) keeps its value."""
    entry = defaultFor(graphic.field)
    setattr(graphic, MARKER, fieldKey(graphic.field))
    return applyEntry(graphic, entry, keep=getattr(graphic, EXPLICIT_COLOURS, ())) if entry else False


def applyOnFieldChange(graphic) -> bool:
    """True when the field changed since the last look and a default was put
    on the graphic.  The first look at a loaded graphic only remembers."""
    key = fieldKey(getattr(graphic, 'field', None))
    seen = getattr(graphic, MARKER, None)
    setattr(graphic, MARKER, key)
    if seen is None or seen == key:
        return False
    entry = defaultFor(graphic.field)
    return applyEntry(graphic, entry) if entry else False


def installCreationHook() -> None:
    """Wrap ``GraphicsDB.storeNewReport`` once so a new graphic starts from its
    field's default colour map.  GW.7 nsh: storeNewReport is the one add path
    (the page's new graphic through addVisualReport, results_api GraphicsAPI.create),
    so both get the default; colours the API caller set explicitly are kept."""
    from foamflow.base.graphic.graphics_db import GraphicsDB
    current = GraphicsDB.storeNewReport
    if getattr(current, '_p4FieldDefault', False):
        return

    def storeNewReport(self, report):
        try:
            applyOnCreate(report)
        except Exception:   # noqa: BLE001 - a default never blocks creation
            logger.warning('colour-map default not applied', exc_info=True)
        return current(self, report)

    storeNewReport._p4FieldDefault = True
    GraphicsDB.storeNewReport = storeNewReport
