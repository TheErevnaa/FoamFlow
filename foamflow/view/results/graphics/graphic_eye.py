#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""The eye of a Results graphic: one place that says what is shown (R11.26, RG-53/54/110/122).

A graphic draws up to four things: the coloured faces, the arrows, the lines and the particles; oil-flow lines, zones
and loaded streamlines are drawn straight into the scene (``sceneKeys``, RG-180). Its eye switches all
of them. ``setShown`` writes the eye into the graphic (what was on is remembered in ``workspace.visibilityFacets`` and
comes back with the eye); ``sync`` brings the drawn parts of one display control to it. The view's
``setGraphicShown`` calls both and then the legend.
"""
from __future__ import annotations

import json
import logging

from foamflow.base.graphic import props_xml

logger = logging.getLogger(__name__)

FACETS = 'workspace.visibilityFacets'


def parts(item) -> tuple[bool, bool, bool]:
    """(faces, arrows, lines) switched on for a display item."""
    return (bool(getattr(item, 'visibility', False)), bool(getattr(item, 'vectorsOn', False)),
            bool(getattr(item, 'streamlinesOn', False)))


def _setParts(item, faces, arrows, lines) -> None:
    item.visibility, item.vectorsOn, item.streamlinesOn = bool(faces), bool(arrows), bool(lines)


def _items(graphic) -> list:
    return list((getattr(graphic, 'displayItems', None) or {}).values())


def _options(graphic) -> dict:
    options = getattr(graphic, 'renderOptions', None)
    return options if options is not None else {}


def _loads(text) -> dict:
    try:
        value = json.loads(text or '')
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


# ---- particles ----------------------------------------------------------- #
def hasParticles(graphic) -> bool:
    """The graphic draws a particle cloud (with or without surfaces)."""
    options = _options(graphic)
    return bool(options.get('particles.cloud')) or (options.get('kind') == 'dpm' and not _items(graphic))


def particleParts(graphic) -> tuple[bool, bool]:
    """(particles, tracks) switched on."""
    if not hasParticles(graphic):
        return False, False
    options = _options(graphic)
    return (props_xml.getBool(options, 'particles.show', True),
            props_xml.getBool(options, 'particles.tracks', False))


def _setParticles(graphic, shown: bool) -> bool:
    options = _options(graphic)
    now = particleParts(graphic)
    if any(now) == shown:
        return False
    if shown:
        kept = _loads(options.get(FACETS))
        particles, tracks = (bool(kept.get('particles')), bool(kept.get('tracks'))) if kept else (True, False)
        if not (particles or tracks):
            particles = True
    else:
        options[FACETS] = json.dumps({'particles': now[0], 'tracks': now[1]})
        particles = tracks = False
    options['particles.show'] = 'true' if particles else 'false'
    options['particles.tracks'] = 'true' if tracks else 'false'
    return True


# ---- oil-flow lines, zones, loaded streamlines ---------------------------- #
SCENE_SHOW = 'workspace.sceneShown'


def hasSceneParts(graphic) -> bool:
    options = _options(graphic)
    return (options.get('oilflow.on') == 'true' or bool(options.get('zones.visible'))
            or props_xml.getBool(options, 'setsVtk.enabled', False))


def sceneShown(graphic) -> bool:
    return hasSceneParts(graphic) and props_xml.getBool(_options(graphic), SCENE_SHOW, True)


def sceneKeys(scene) -> list:
    return [key for key in list(scene.items()) if str(key) == 'oilflow' or str(key).startswith(('zone:', 'setsVtk:'))]


def syncScene(graphic, scene, shown: bool = True) -> None:
    """The parts a graphic draws straight into the scene follow its eye (all off when ``shown`` is False: a saved
    scene hides the graphic; its particles too)."""
    from foamflow.view.results.graphics import particles_panel as pp
    changed = False
    particles = [k for k in (pp.ITEM_KEY, pp.TRACKS_KEY, pp.INJECTORS_KEY) if scene.item(k) is not None]
    for key in particles:
        item = scene.item(key)
        if hasattr(item, 'setVisible') and item.isVisible() != bool(shown):
            item.setVisible(shown)
            changed = True
    shown = bool(shown) and sceneShown(graphic)
    for key in sceneKeys(scene):
        item = scene.item(key)
        if item.isVisible() != shown:
            item.setVisible(shown)
            changed = True
    if changed:
        scene._rebuildRepeats()         # mirrored copies take the visibility of their original


def takeSceneRange(graphic, item) -> None:
    """The scale of a graphic without surfaces covers the values of what it loaded (it was 0 to 1)."""
    from foamflow.base.constants import VectorComponent
    mapper = getattr(item, '_mapper', None)
    if mapper is None:
        return
    mapper.Update()
    data = mapper.GetInput()
    array = data.GetPointData().GetArray(item._colorArray or '') if data is not None else None
    if array is None or not array.GetNumberOfTuples():
        return
    component = {VectorComponent.X: 0, VectorComponent.Y: 1, VectorComponent.Z: 2}.get(
        getattr(graphic, 'fieldComponent', None), -1) if array.GetNumberOfComponents() > 1 else 0
    graphic.rangeWithoutSurfaces = tuple(array.GetRange(component))
    if not _items(graphic):
        graphic.rangeMin, graphic.rangeMax = graphic.rangeWithoutSurfaces


# ---- the eye ------------------------------------------------------------- #
def isShown(graphic) -> bool:
    """The eye is on: at least one part of the graphic is switched on."""
    if graphic is None:
        return False
    items = _items(graphic)
    if not items and not hasParticles(graphic) and not hasSceneParts(graphic):
        return True                                 # it draws something the display items do not describe
    return any(any(parts(item)) for item in items) or any(particleParts(graphic)) or sceneShown(graphic)


def _default(kind: str) -> tuple[bool, bool, bool]:
    if kind == 'vectors':
        return False, True, False
    if kind in ('pathlines', 'streamlines'):
        return False, False, True
    return True, False, False


def _kind(graphic, hint: str) -> str:
    if hint:
        return hint
    try:
        from foamflow.base.graphic.graphic_kind import kindOf
        return kindOf(graphic)
    except Exception:       # noqa: BLE001 - a partly built graphic: faces
        logger.debug('graphic kind unreadable', exc_info=True)
        return ''


def setShown(graphic, shown: bool, kind: str = '') -> list:
    """Write the eye into ``graphic``; returns the display items that changed (the graphic itself comes last when
    its particles changed). A part the user had switched off stays off when the eye comes back."""
    shown = bool(shown)
    if graphic is None or isShown(graphic) == shown:
        return []
    changed = []
    items = _items(graphic)
    if not shown:
        for item in items:
            now = parts(item)
            item.properties[FACETS] = json.dumps(dict(zip(('surface', 'vectors', 'pathlines'), now)))
            if any(now):
                _setParts(item, False, False, False)
                changed.append(item)
    else:
        kept = [_loads(item.properties.get(FACETS)) for item in items]
        nothing = not any(any(k.values()) for k in kept)
        for item, facets in zip(items, kept):
            if facets and not nothing:
                wanted = (facets.get('surface'), facets.get('vectors'), facets.get('pathlines'))
            else:
                wanted = _default(_kind(graphic, kind))
            before = parts(item)
            _setParts(item, *wanted)
            if parts(item) != before:
                changed.append(item)
    if hasParticles(graphic) and _setParticles(graphic, shown):
        changed.append(graphic)
    if hasSceneParts(graphic) and sceneShown(graphic) != shown:
        _options(graphic)[SCENE_SHOW] = 'true' if shown else 'false'
        if not any(c is graphic for c in changed):
            changed.append(graphic)
    return changed


def snapshot(graphic) -> dict:
    """What ``restore`` needs to put the eye back exactly as it is now."""
    options = _options(graphic)
    keys = ('particles.show', 'particles.tracks', FACETS, SCENE_SHOW)
    return {'items': [(item, parts(item), item.properties.get(FACETS)) for item in _items(graphic)],
            'options': {key: options.get(key) for key in keys}}


def restore(graphic, state: dict) -> None:
    def put(bag, key, value):
        if value is None:
            bag.pop(key, None)
        else:
            bag[key] = value
    for item, now, facets in state['items']:
        _setParts(item, *now)
        put(item.properties, FACETS, facets)
    for key, value in state['options'].items():
        put(_options(graphic), key, value)


# ---- the drawn parts of one display control ------------------------------- #
def sync(control, shown: bool = True) -> None:
    """Every actor and legend of ``control`` follows its display item (all off when ``shown`` is False)."""
    faces, arrows, lines = parts(control._displayItem) if shown else (False, False, False)
    for names, on in ((('_scaffoldActor', '_contourLinesActor', '_capActor'), faces),
                      (('_vectorActor', '_vectorLegend'), arrows),
                      (('_streamActor', '_streamArrowActor', '_seedPreviewActor', '_streamLegend'), lines)):
        for name in names:
            actor = getattr(control, name, None)
            if actor is not None:
                actor.SetVisibility(on)
    from foamflow.view.results.graphics import display_control, display_extras
    display_extras._syncOverlayVisibility(control, faces)
    display_control._syncFrame(control)         # RG-59: the selection frame goes and comes with the parts
    timer = getattr(control, '_pulseTimer', None)
    pulse = getattr(control, '_pulseActor', None)
    if pulse is not None and not lines:
        if timer is not None:
            timer.stop()
        pulse.SetVisibility(False)
    elif pulse is not None and timer is not None and not timer.isActive():
        control._setUpPulse()


def missingParts(control) -> bool:
    """Arrows or lines are switched on but were never built (the graphic was opened with its eye off)."""
    _faces, arrows, lines = parts(control._displayItem)
    return bool((arrows and getattr(control, '_vectorActor', None) is None)
                or (lines and getattr(control, '_streamActor', None) is None))


# ---- what the graphic's own legend describes ------------------------------ #
def needsLegend(graphic) -> bool:
    """A part that is shown takes its colours from the graphic's own scale (RG-93, RG-99)."""
    from foamflow.base.constants import VectorComponent
    from foamflow.openfoam.solver_field import getSolverFieldName
    items = _items(graphic)
    if not items and hasSceneParts(graphic):        # oil-flow lines and zones have one plain colour each
        return props_xml.getBool(_options(graphic), 'setsVtk.enabled', False)
    if not items:
        return not hasParticles(graphic)
    for item in items:
        faces, arrows, lines = parts(item)
        if getattr(item, 'solidColor', False):
            continue
        properties = getattr(item, 'properties', None) or {}
        if faces:
            return True
        if arrows:
            own = props_xml.getStr(properties, 'vector.colorField', '')
            magnitude = getattr(graphic, 'fieldComponent', None) in (None, VectorComponent.MAGNITUDE)
            try:
                same = not own or (own == getSolverFieldName(graphic.field) and magnitude)
            except Exception:       # noqa: BLE001 - a graphic without a field yet
                same = True
            if same:
                return True
        if lines and props_xml.getStr(properties, 'stream.colorMode', 'field') not in ('tof', 'seedId'):
            return True
    return False
