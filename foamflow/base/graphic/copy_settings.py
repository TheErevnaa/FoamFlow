#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Copy one graphic's settings onto existing graphics (P4 GFX-39).

Fluent's "copy settings" carries a graphic's display settings to other graphics
of the same type and leaves what each graphic *is* alone.  Here that is:

copied    every stored Graphic setting (field, component, colour map and range,
          vectors, streamline integration, line width ...), the ``renderOptions``
          (colour-map bar, lights, scene, annotations, repeats, particle and
          custom-definition options ...) and, onto EVERY display item of the
          target, the source's first item appearance and ``properties``.
kept      the target's uuid, name, time, its display items (the surfaces it is
          drawn on), and the identity / geometry keys below.

Qt-free; the caller saves and notifies the targets (``notifyReportUpdated``).
"""
from __future__ import annotations

import copy

from foamflow.base.graphic.graphic_kind import customKindOf, kindOf

# Graphic attributes copied (the toElement fields minus uuid/name/time/items).
GRAPHIC_ATTRS = (
    'field', 'fieldComponent', 'fieldDisplayName', 'numberOfLevels', 'useNodeValues',
    'relevantScaffoldsOnly', 'useCustomRange', 'customRangeMin', 'customRangeMax',
    'clipToRange', 'useCustomColorScheme', 'colorScheme', 'customMinColor',
    'customMaxColor', 'includeVectors', 'vectorField', 'vectorScaleFactor',
    'vectorNumMax', 'vectorFixedLength', 'stepSize', 'maxSteps', 'maxLength',
    'accuracyControl', 'tolerance', 'streamlineType', 'lineWidth')

# renderOptions keys that say what/where the graphic is, never copied.
KEPT_OPTIONS = ('kind', 'custom.kind', 'region', 'oilflow.patch', 'oilflow.on',
                'setsVtk.dirs', 'setsVtk.enabled', 'zones.visible', 'views.named', 'colormap.linkGroup', 'colormap.ownScale')
KEPT_OPTION_PREFIXES = ('viewports.',)

# DisplayItem appearance copied onto each target item.
ITEM_ATTRS = ('visibility', 'opacity', 'solidColor', 'color', 'edges', 'faces',
              'frontFaceCulling', 'vectorsOn', 'streamlinesOn', 'maxNumberOfSamplePoints',
              'streamlinesIntegrateForward', 'streamlinesIntegrateBackward')
# item properties tied to the target's own geometry (seed points/lines).
KEPT_ITEM_PREFIXES = ('seed.',)


def kindKey(graphic) -> tuple[str, str]:
    return kindOf(graphic), customKindOf(graphic)


def compatible(source, target) -> bool:
    """Settings copy only between graphics of the same kind (and custom kind)."""
    return target is not source and kindKey(source) == kindKey(target)


def candidates(source, graphics) -> list:
    """The graphics ``source``'s settings can be copied to."""
    return [g for g in graphics if compatible(source, g)]


def _keptOption(key: str) -> bool:
    return key in KEPT_OPTIONS or key.startswith(KEPT_OPTION_PREFIXES)


def _value(v):
    try:
        return copy.copy(v)          # QColor copies; enums/str/int return themselves
    except Exception:   # noqa: BLE001
        return v


def copyGraphic(source, target) -> list[str]:
    """Copy ``source``'s settings onto ``target`` in place; returns the names
    of what changed (``attr``, ``renderOptions[key]``, ``item.attr``...)."""
    if not compatible(source, target):
        raise ValueError('settings copy needs two graphics of the same kind')
    changed = []
    for attr in GRAPHIC_ATTRS:
        new = getattr(source, attr)
        if getattr(target, attr) != new:
            setattr(target, attr, _value(new))
            changed.append(attr)

    src, dst = source.renderOptions, target.renderOptions
    for key in [k for k in dst if not _keptOption(k) and k not in src]:
        del dst[key]
        changed.append(f'renderOptions[{key}]')
    for key, value in src.items():
        if _keptOption(key) or dst.get(key) == value:
            continue
        dst[key] = copy.deepcopy(value)
        changed.append(f'renderOptions[{key}]')

    items = list(source.displayItems.values())
    if items:
        first = items[0]
        for item in target.displayItems.values():
            for attr in ITEM_ATTRS:
                new = getattr(first, attr)
                if getattr(item, attr) != new:
                    setattr(item, attr, _value(new))
                    changed.append(f'item.{attr}')
            props = item.properties
            for key in [k for k in props
                        if not k.startswith(KEPT_ITEM_PREFIXES) and k not in first.properties]:
                del props[key]
                changed.append(f'item.properties[{key}]')
            for key, value in first.properties.items():
                if key.startswith(KEPT_ITEM_PREFIXES) or props.get(key) == value:
                    continue
                props[key] = value
                changed.append(f'item.properties[{key}]')
    return changed


async def copyTo(source, targets) -> dict:
    """Copy onto each target, then save + notify it (redraws its views).
    Returns {target uuid: changed names}."""
    out = {}
    for target in targets:
        out[target.uuid] = copyGraphic(source, target)
        await target.notifyReportUpdated()
    return out
