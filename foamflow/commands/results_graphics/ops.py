# -*- coding: utf-8 -*-
"""Operations of the Results graphics pages (work package S6-3).

Every store write of the S6-3 views is one of these model-layer persists:

* ``Graphic.saveToCoreDB`` / ``ResultsObjectsService.save_graphic`` (an option
  change of the graphic view's panels, the zones panel, the lights dialog ...)
  -> ``results.graphic_edit.save``;
* ``Graphic.notifyReportUpdated`` (OK of the colour-map dialog, the legend
  pop-up, the workspace graphic editor: persist, then redraw every view of the
  graphic) -> ``results.graphic_edit.apply``;
* ``DisplayItem.markUpdated`` (a display item's appearance: its graphic is
  persisted through the item's signal, then the views redraw)
  -> ``results.graphic_edit.item_apply``;
* ``Graphic.addDisplayItem`` / ``removeDisplayItem`` (the graphic dialog's
  surface list, the workspace editor's custom items, the quick graphic)
  -> ``results.graphic_edit.item_add`` / ``item_remove``;
* ``graphic_draft.discardUnadded`` (Cancel of a never-added graphic)
  -> ``results.graphic_edit.discard_draft``.

The window passes its live objects (in-process). A JSON caller names the
graphic by its uuid (the open project's graphics) and gives the values to
change as ``patch`` / ``render_options`` / ``items``: keys are the tags of the
stored ``graphic`` element (``numberOfLevels``, ``colorScheme``,
``customMinColor`` ...), values their stored text (a boolean may be given as
true/false). The patched element is read back with the model's own reader
(``Graphic.fromElement``), so a JSON caller gets the model's own refusals, and
the persist runs the model's own validation (``graphicProblems``; the live
graphic is put back to what is stored when it is refused).
"""
from __future__ import annotations

import copy
from typing import Optional
from uuid import UUID

from ..errors import FIELD_CODES, Conflict, FieldError, NoCase, NotFound, ValidationFailed
from ..operations import Operation, Param

FAMILY = 'results.graphic_edit'     # not 'results.graphics': the adapters' contract ops
_SRC = 'base.graphic.graphic'

#: element tags a JSON patch may set (Graphic.toElement, minus uuid / renderOptions / displayItems)
GRAPHIC_TAGS = ('name', 'fieldCategory', 'fieldCodeName', 'fieldComponent', 'time', 'fieldDisplayName',
                'numberOfLevels', 'useNodeValues', 'relevantScaffoldsOnly', 'useCustomRange',
                'customRangeMin', 'customRangeMax', 'clipToRange', 'useCustomColorScheme', 'colorScheme',
                'customMinColor', 'customMaxColor', 'includeVectors', 'vectorFieldCategory',
                'vectorFieldCodeName', 'vectorScaleFactor', 'vectorNumMax', 'vectorFixedLength', 'stepSize',
                'maxSteps', 'maxLength', 'accuracyControl', 'tolerance', 'streamlineType', 'lineWidth')
#: element tags a JSON item patch may set (DisplayItem.toElement, minus scaffoldUuid / properties)
ITEM_TAGS = ('visibility', 'opacity', 'solidColor', 'color', 'edges', 'faces', 'frontFaceCulling',
             'vectorsOn', 'streamlinesOn', 'maxNumberOfSamplePoints', 'streamlinesIntegrateForward',
             'streamlinesIntegrateBackward', 'itemType')


# --------------------------------------------------------------------- resolution
def _bad(field: str, code: str, message: str, cause=None):
    return ValidationFailed(errors=[FieldError(field, code, message, cause=cause)])


def _uuid(value, field: str) -> UUID:
    try:
        return value if isinstance(value, UUID) else UUID(str(value))
    except (TypeError, ValueError, AttributeError):
        raise _bad(field, 'wrong_type', f'{field} must be a uuid') from None


def _db():
    from foamflow.base.graphic.graphics_db import GraphicsDB
    return GraphicsDB()


def need_case() -> None:
    """A graphic named by uuid is the open project's: none open -> no_case.
    (The operations are ``needs_case: false`` so that the window's live
    objects reach the model as before; the model is the judge of its store.)"""
    from foamflow.coredb import coredb
    if not coredb.loaded():
        raise NoCase('no project is open')


def _live(graphic) -> bool:
    """In-process: the window's graphic object (anything but a JSON value: a JSON
    caller names a graphic by its uuid text)."""
    return graphic is not None and not isinstance(graphic, (str, bytes, UUID, int, float, dict, list, tuple))


def resolve_graphic(graphic, field: str = 'graphic'):
    """The live graphic: the object itself (in-process) or the open project's
    graphic of that uuid."""
    if _live(graphic):
        return graphic
    uid = _uuid(graphic, field)
    need_case()
    found = _db().getVisualReports().get(uid)
    if found is None:
        raise NotFound(f'no graphic {graphic!s}', field=field, reason='unknown_graphic', id=str(graphic))
    return found


def _owner(item):
    """The graphic holding the live display item ``item`` (None: none does,
    or no project is open)."""
    from foamflow.coredb import coredb
    if not coredb.loaded():
        return None
    for g in _db().getVisualReports().values():
        if any(i is item for i in g.displayItems.values()):
            return g
    return None


def resolve_item(item, graphic=None, field: str = 'item'):
    """(display item, graphic or None): the live item itself, or the item of
    the scaffold uuid ``item`` in ``graphic``."""
    if hasattr(item, 'markUpdated'):          # the window's live item (duck-typed, as _live)
        return item, (resolve_graphic(graphic) if graphic is not None else _owner(item))
    if graphic is None:
        raise _bad('graphic', 'missing', 'name the graphic of the display item')
    g = resolve_graphic(graphic)
    uid = _uuid(item, field)
    if uid not in g.displayItems:
        raise NotFound(f'graphic {g.name!r} shows no surface {uid}', field=field, reason='unknown_item',
                       id=str(uid))
    return g.displayItems[uid], g


# --------------------------------------------------------------------- the JSON patch
def _text(value) -> str:
    if isinstance(value, bool):
        return 'true' if value else 'false'
    return str(value)


def _set_tags(element, values: dict, allowed: tuple, field: str):
    from foamflow.coredb.libdb import nsmap
    for key, value in values.items():
        if key not in allowed:
            raise _bad(f'{field}.{key}', 'unknown_field', f'{key} is not a stored {field} value')
        if value is None or isinstance(value, (dict, list)):
            raise _bad(f'{field}.{key}', 'wrong_type', f'{key} takes a string, number or boolean')
        node = element.find(key, namespaces=nsmap)
        node.text = _text(value)


def _merge_props(element, tag: str, current: dict, changes: Optional[dict], field: str):
    """Replace ``element``'s <tag> property list by ``current`` merged with
    ``changes`` (a null value removes the key)."""
    from foamflow.base.graphic.props_xml import propsToElement
    from foamflow.coredb.libdb import nsmap
    if changes is None:
        return
    if not isinstance(changes, dict):
        raise _bad(field, 'wrong_type', f'{field} must be an object')
    merged = dict(current)
    for key, value in changes.items():
        if value is None:
            merged.pop(key, None)
        elif isinstance(value, (dict, list)):
            raise _bad(f'{field}.{key}', 'wrong_type', 'a property value is a string, number or boolean')
        else:
            merged[str(key)] = _text(value)
    old = element.find(tag, namespaces=nsmap)
    new = propsToElement(tag, merged)
    if old is None:
        element.append(new)
    else:
        old.getparent().replace(old, new)


def patched_element(graphic, patch=None, render_options=None, items=None):
    """``graphic``'s stored element with the JSON changes applied, read back by
    the model (ValidationFailed when the model cannot read it)."""
    from foamflow.base.graphic.graphic import Graphic
    from foamflow.coredb.libdb import nsmap
    element = copy.deepcopy(graphic.toElement())
    for name, value in (('patch', patch), ('items', items)):
        if value is not None and not isinstance(value, dict):
            raise _bad(name, 'wrong_type', f'{name} must be an object')
    _set_tags(element, patch or {}, GRAPHIC_TAGS, 'patch')
    _merge_props(element, 'renderOptions', graphic.renderOptions, render_options, 'render_options')
    for key, change in (items or {}).items():
        uid = _uuid(key, f'items.{key}')
        if uid not in graphic.displayItems:
            raise NotFound(f'graphic {graphic.name!r} shows no surface {uid}', field=f'items.{key}',
                           reason='unknown_item', id=str(uid))
        if not isinstance(change, dict):
            raise _bad(f'items.{key}', 'wrong_type', 'an item change is an object')
        node = next(e for e in element.find('displayItems', namespaces=nsmap)
                    if e.findtext('scaffoldUuid', namespaces=nsmap) == str(uid))
        change = dict(change)
        properties = change.pop('properties', None)
        _set_tags(node, change, ITEM_TAGS, f'items.{key}')
        _merge_props(node, 'properties', graphic.displayItems[uid].properties, properties,
                     f'items.{key}.properties')
    try:
        Graphic.fromElement(element)
    except Exception as exc:          # noqa: BLE001 - the model's reader refused a value
        raise _bad('patch', 'schema_refused', f'the graphic cannot hold these values: {exc}', cause=exc) from exc
    return element


def _restore(graphic, element):
    """``restoreGraphicFromElement`` that keeps a value the patch did not change
    as the live object held it (the reader turns an int opacity 1 into 1.0,
    which would store '1.0' for a value nobody changed)."""
    from foamflow.base.graphic import graphic as M
    old = {name: getattr(graphic, name) for name in M._PERSISTED_GRAPHIC_FIELDS}
    olds = {uid: {name: getattr(item, name) for name in M._PERSISTED_ITEM_FIELDS}
            for uid, item in graphic.displayItems.items()}
    M.restoreGraphicFromElement(graphic, element)
    for name, value in old.items():
        if type(value) is not type(getattr(graphic, name)) and _same(value, getattr(graphic, name)):
            setattr(graphic, name, value)
    for uid, values in olds.items():
        item = graphic.displayItems.get(uid)
        for name, value in values.items():
            if type(value) is not type(getattr(item, name)) and _same(value, getattr(item, name)):
                setattr(item, name, value)


def _same(a, b) -> bool:
    try:
        return bool(a == b)
    except Exception:          # noqa: BLE001 - incomparable values are different
        return False


def _apply_json(graphic, patch, render_options, items):
    if patch is None and render_options is None and items is None:
        return
    from foamflow.coredb.libdb import nsmap
    element = patched_element(graphic, patch, render_options, items)
    _restore(graphic, element)
    # the reader puts the default in place of an empty display name; the window
    # stores the text it holds, empty included
    graphic.fieldDisplayName = element.findtext('fieldDisplayName', namespaces=nsmap) or ''


# FF-0741: a graphic Problem's kind -> the published field code (the kind kept as ``reason``)
_FIELD_CODE = {'required': 'missing', 'not_positive': 'out_of_range', 'log_range': 'out_of_range',
               'range_order': 'cross_field', 'invalid_colour': 'schema_refused',
               'not_a_number_list': 'not_a_number', 'field_not_written': 'not_a_choice',
               'needs_limited_field': 'not_a_choice'}


def _problem_error(p, exc) -> FieldError:
    if p.code in FIELD_CODES:
        return FieldError(p.path, p.code, p.message, cause=exc)
    code = _FIELD_CODE.get(p.code, 'schema_refused')
    extra = {'rule': p.code, 'fields': []} if code == 'cross_field' else {}
    return FieldError(p.path, code, p.message, cause=exc, reason=p.code, **extra)


def _refusal(exc) -> ValidationFailed:
    """The model's validation refusal (GraphicValidationError) -> validation_failed, cause kept."""
    return ValidationFailed(str(exc), errors=[_problem_error(p, exc) for p in exc.problems], cause=exc)


def _persist(graphic):
    from foamflow.base.graphic.validation import GraphicValidationError
    from foamflow.services.results.results_objects_service import ResultsObjectsService
    try:
        ResultsObjectsService.save_graphic(graphic)       # the window's own persist (Graphic.saveToCoreDB)
    except GraphicValidationError as exc:
        raise _refusal(exc) from exc


def _record(graphic) -> dict:
    uid = getattr(graphic, 'uuid', None)
    return {'id': None if uid is None else str(uid), 'name': getattr(graphic, 'name', None)}


# --------------------------------------------------------------------- operations
def save(graphic, patch=None, render_options=None, items=None) -> dict:
    """Persist the graphic (``Graphic.saveToCoreDB``), after the JSON changes."""
    g = resolve_graphic(graphic)
    _apply_json(g, patch, render_options, items)
    _persist(g)
    return _record(g)


async def apply(graphic, patch=None, render_options=None, items=None) -> dict:
    """Persist the graphic, then redraw its views (``notifyReportUpdated``)."""
    g = resolve_graphic(graphic)
    _apply_json(g, patch, render_options, items)
    from foamflow.base.graphic.validation import GraphicValidationError
    try:
        await g.notifyReportUpdated()          # the model's own persist + redraw
    except GraphicValidationError as exc:
        raise _refusal(exc) from exc
    return _record(g)


async def item_apply(item, graphic=None, patch=None) -> dict:
    """A display item changed (``DisplayItem.markUpdated``): its graphic is
    persisted through the item's signal and the views redraw."""
    live, g = resolve_item(item, graphic)
    if patch is not None:
        if g is None:
            raise _bad('graphic', 'missing', 'name the graphic of the display item')
        _restore(g, patched_element(g, items={str(live.scaffoldUuid): patch}))
    await live.markUpdated()
    out = {'scaffold': str(getattr(live, 'scaffoldUuid', ''))}
    if g is not None:
        out.update(graphic=str(g.uuid))
    return out


async def item_add(graphic, item) -> dict:
    """Add a display item (``Graphic.addDisplayItem``). JSON: ``item`` is
    ``{scaffold, itemType?, properties?}``; the item's data is cut from the
    graphic's loaded mesh when it has one."""
    g = resolve_graphic(graphic)
    if not (hasattr(item, 'markUpdated') and hasattr(item, 'scaffoldUuid')):
        item = await _new_item(g, item)
    if item.scaffoldUuid in g.displayItems:
        raise Conflict(f'graphic {g.name!r} already shows surface {item.scaffoldUuid}', reason='duplicate_item',
                       id=str(item.scaffoldUuid))
    await g.addDisplayItem(item)
    return {'graphic': str(g.uuid), 'scaffold': str(item.scaffoldUuid)}


async def _new_item(g, spec):
    from foamflow.base.graphic.display_item import DisplayItem
    from foamflow.base.scaffold.scaffolds_db import ScaffoldsDB
    if not isinstance(spec, dict):
        raise _bad('item', 'wrong_type', 'item must be an object {scaffold, itemType?, properties?}')
    unknown = set(spec) - {'scaffold', 'itemType', 'properties'}
    if unknown:
        raise _bad(f'item.{sorted(unknown)[0]}', 'unknown_field', 'item takes scaffold, itemType, properties')
    uid = _uuid(spec.get('scaffold'), 'item.scaffold')
    scaffold = ScaffoldsDB().findScaffold(uid)
    if scaffold is None:
        raise NotFound(f'no surface {uid}', field='item.scaffold', reason='unknown_surface', id=str(uid))
    props = spec.get('properties') or {}
    if not isinstance(props, dict):
        raise _bad('item.properties', 'wrong_type', 'properties must be an object')
    dataSet = await scaffold.getDataSet(g.polyMesh) if g.polyMesh is not None else None
    return DisplayItem(scaffoldUuid=uid, dataSet=dataSet, itemType=str(spec.get('itemType') or 'scaffold'),
                       properties={str(k): _text(v) for k, v in props.items()})


async def item_remove(graphic, scaffold) -> dict:
    """Remove a display item (``Graphic.removeDisplayItem``)."""
    g = resolve_graphic(graphic)
    uid = _uuid(scaffold, 'scaffold')
    if uid not in g.displayItems:
        raise NotFound(f'graphic {g.name!r} shows no surface {uid}', field='scaffold', reason='unknown_item',
                       id=str(uid))
    await g.removeDisplayItem(uid)
    return {'graphic': str(g.uuid), 'removed': str(uid)}


def discard_draft(graphic) -> bool:
    """Cancel of a graphic never added to the project: its stored copy is
    removed (``graphic_draft.discardUnadded``). False: nothing removed."""
    from foamflow.services.results.graphic_draft import discardUnadded
    if _live(graphic):
        return bool(discardUnadded(graphic))
    uid = _uuid(graphic, 'graphic')
    need_case()
    live = _db().getVisualReports().get(uid)
    if live is not None:
        return bool(discardUnadded(live))
    from foamflow.coredb import coredb
    path = f'/graphics/graphic[uuid="{uid}"]'
    with coredb.CoreDB():
        if not coredb.CoreDB().exists(path):
            return False
        coredb.CoreDB().removeElement(path)
    return True


def get(graphic) -> dict:
    """The graphic's stored values (the element tags a patch takes)."""
    from foamflow.coredb.libdb import nsmap
    g = resolve_graphic(graphic)
    element = g.toElement()
    values = {tag: element.findtext(tag, namespaces=nsmap) for tag in GRAPHIC_TAGS}
    items = {}
    for uid, item in g.displayItems.items():
        node = item.toElement()
        items[str(uid)] = dict({tag: node.findtext(tag, namespaces=nsmap) for tag in ITEM_TAGS},
                               properties=dict(item.properties))
    return {'id': str(g.uuid), 'values': values, 'render_options': dict(g.renderOptions), 'items': items}


def _colormap_check(values) -> list:
    from .rules import colormap_check
    return colormap_check(values)


DEFAULT_KEYS = ('scheme', 'useCustomColorScheme', 'customMinColor', 'customMaxColor', 'reverse', 'imported',
                'importedName')


def _field_key(field: str) -> str:
    return str(field or '').strip()      # '' is no field: the store answers None / False, as for the window


def colormap_default_get(field: str):
    """The colour map stored as the default of ``field`` (null: none)."""
    from foamflow.base.render import colormap_defaults as D
    return D.defaultFor(_field_key(field))


def colormap_default_set(field: str, entry: dict) -> bool:
    """"Save as field default" (the user's colormap_defaults.json). False: not written."""
    from foamflow.base.graphic.color_scheme import ColormapScheme
    from foamflow.base.render import colormap_defaults as D
    key = _field_key(field)
    unknown = sorted(set(entry) - set(DEFAULT_KEYS))
    if unknown:
        raise _bad(f'entry.{unknown[0]}', 'unknown_field', f'an entry takes {", ".join(DEFAULT_KEYS)}')
    try:
        ColormapScheme(entry.get('scheme'))
    except ValueError:
        raise _bad('entry.scheme', 'not_a_choice', f'{entry.get("scheme")!r} is not a colour map') from None
    for name in ('customMinColor', 'customMaxColor'):
        text = str(entry.get(name, ''))
        if len(text) != 7 or text[0] != '#' or any(c not in '0123456789abcdefABCDEF' for c in text[1:]):
            raise _bad(f'entry.{name}', 'wrong_type', f'{name} is a #rrggbb colour')
    return bool(D.saveDefault(key, D.entryFrom(entry['scheme'], bool(entry.get('useCustomColorScheme')),
                                               entry['customMinColor'], entry['customMaxColor'],
                                               bool(entry.get('reverse')), entry.get('imported') or '',
                                               entry.get('importedName') or '')))


def colormap_default_clear(field: str) -> bool:
    """"Forget default". False: the field had none (or it was not written)."""
    from foamflow.base.render import colormap_defaults as D
    return bool(D.clearDefault(_field_key(field)))


def colormap_export(path: str, points, name: str = '', opacity: str = '') -> dict:
    """Export (.json): the control points as a ParaView colour-map preset."""
    import json
    from foamflow.base.render import colormap_options as O
    from foamflow.core_utils.atomic_io import atomic_path
    from ..errors import ExecutionFailed
    try:
        pts = [(float(t), O.rgbToHex(*O.hexToRgb(c))) for t, c in points]
    except (TypeError, ValueError):
        raise _bad('points', 'wrong_type', 'points are [[t 0..1, "#rrggbb"], ...]') from None
    if len(pts) < 2:
        raise _bad('points', 'out_of_range', 'a colour map needs two points or more')
    try:
        parsed = O.parseOpacity(opacity or '')
    except ValueError:
        parsed = None          # the window's rule: an unreadable opacity is left out
    preset = O.paraviewPreset(name, pts, parsed)
    try:
        with atomic_path(path) as tmp, open(tmp, 'w', encoding='utf-8') as f:
            json.dump(preset, f, indent=1)
    except OSError as exc:
        raise ExecutionFailed(str(exc), cause=exc, reason='os_error', path=str(path)) from exc
    return {'path': str(path), 'points': len(pts)}


async def colormap_import(graphic, path: str) -> dict:
    """Import ParaView Colour Map (.json): the preset's RGBPoints and name are
    stored on the graphic (renderOptions colormap.imported / importedName),
    which is persisted and redrawn."""
    import json
    from .rules import read_colormap_preset
    g = resolve_graphic(graphic)
    try:
        points, name = read_colormap_preset(path)
    except OSError as exc:            # the file itself (SH-008)
        from ..errors import ExecutionFailed
        raise ExecutionFailed(f'Could not read preset: {exc}', cause=exc, reason='os_error',
                              path=str(path)) from exc
    except Exception as exc:          # noqa: BLE001 - the window's rule: any other reading failure
        raise ValidationFailed(errors=[FieldError('path', 'schema_refused', f'Could not read preset: {exc}',
                                                  cause=exc, rule='unreadable')]) from exc
    g.renderOptions['colormap.imported'] = json.dumps(points)
    g.renderOptions['colormap.importedName'] = name
    await apply(g)
    return {'id': str(g.uuid), 'name': name, 'values': len(points) if isinstance(points, list) else 0}


# --------------------------------------------------------------------- registration
GRAPHIC_DESC = 'the graphic uuid (an open-project graphic); in-process: the live Graphic'
GRAPHIC_SCHEMA = {'type': 'string', 'description': GRAPHIC_DESC, 'x-also-in-process': 'a live Graphic'}
_GRAPHIC = Param('graphic', 'any', description=GRAPHIC_DESC, schema=GRAPHIC_SCHEMA)
_PATCH = Param('patch', 'object', required=False, default=None, nullable=True,
               description='stored graphic values to change: {tag: text}, tags as results.graphic_edit.get '
                           'values (numberOfLevels, colorScheme, customMinColor #rrggbb ...)')
_ROPTS = Param('render_options', 'object', required=False, default=None, nullable=True,
               description='render options merged over the stored ones ({key: text}; null removes a key)')
_ITEMS = Param('items', 'object', required=False, default=None, nullable=True,
               description='{scaffold uuid: {item tag: text, properties?: {key: text|null}}}')
_ERRS = ('validation_failed', 'not_found', 'no_case')    # no_case: a graphic named by uuid with no project open
_FIELD = Param('field', 'string', description='the field code name (e.g. U, p)')


def operations() -> list:
    return [
        Operation('results.graphic_edit.save', FAMILY, save, (_GRAPHIC, _PATCH, _ROPTS, _ITEMS),
                  result='object', errors=_ERRS, writes=True, transaction='layer',
                  description='edit: persist the graphic (Graphic.saveToCoreDB) after the changes given. '
                              'Result {id, name}', needs_case=True, source=_SRC + '.Graphic.saveToCoreDB'),
        Operation('results.graphic_edit.apply', FAMILY, apply, (_GRAPHIC, _PATCH, _ROPTS, _ITEMS),
                  result='object', errors=_ERRS, writes=True, transaction='layer', long_running=True,
                  description='edit: persist the graphic, then redraw its views (notifyReportUpdated). '
                              'Result {id, name}', needs_case=True, source=_SRC + '.Graphic.notifyReportUpdated'),
        Operation('results.graphic_edit.item_apply', FAMILY, item_apply,
                  (Param('item', 'any', description='the scaffold uuid of the display item; in-process: the '
                                                    'live DisplayItem',
                         schema={'type': 'string', 'description': 'the scaffold uuid of the display item',
                                 'x-also-in-process': 'a live DisplayItem'}),
                   Param('graphic', 'any', required=False, default=None, nullable=True,
                         description=GRAPHIC_DESC + ' (needed with a uuid item)',
                         schema={'type': ['string', 'null'], 'description': GRAPHIC_DESC + ' (needed with a uuid item)',
                                 'x-also-in-process': 'a live Graphic'}),
                   Param('patch', 'object', required=False, default=None, nullable=True,
                         description='{item tag: text, properties?: {key: text|null}}')),
                  result='object', errors=_ERRS, writes=True, transaction='layer', long_running=True,
                  description='edit: a display item changed; its graphic is persisted and redrawn '
                              '(DisplayItem.markUpdated). Result {scaffold, graphic?}',
                  needs_case=True, source='base.graphic.display_item.DisplayItem.markUpdated'),
        Operation('results.graphic_edit.item_add', FAMILY, item_add,
                  (_GRAPHIC, Param('item', 'any', description='{scaffold: uuid, itemType?: string, properties?: '
                                                              'object}; in-process: a DisplayItem',
                                   schema={'type': 'object', 'required': ['scaffold'],
                                           'properties': {'scaffold': {'type': 'string'},
                                                          'itemType': {'type': 'string'},
                                                          'properties': {'type': 'object'}},
                                           'description': '{scaffold: uuid, itemType?: string, properties?: object}',
                                           'x-also-in-process': 'a DisplayItem'})),
                  result='object', errors=_ERRS + ('conflict',), writes=True, transaction='layer',
                  long_running=True, description='edit: show a surface in the graphic (addDisplayItem). '
                                                 'Result {graphic, scaffold}',
                  needs_case=True, source=_SRC + '.Graphic.addDisplayItem'),
        Operation('results.graphic_edit.item_remove', FAMILY, item_remove,
                  (_GRAPHIC, Param('scaffold', 'string', description='the scaffold uuid of the item')),
                  result='object', errors=_ERRS, writes=True, transaction='layer', long_running=True,
                  description='edit: stop showing a surface in the graphic (removeDisplayItem). '
                              'Result {graphic, removed}', needs_case=True, source=_SRC + '.Graphic.removeDisplayItem'),
        Operation('results.graphic_edit.discard_draft', FAMILY, discard_draft, (_GRAPHIC,),
                  result='boolean', errors=('validation_failed', 'no_case'), writes=True, transaction='layer',
                  description='edit: remove the stored copy of a graphic never added to the project '
                              '(Cancel of a new graphic). False: nothing removed',
                  needs_case=True, source='services.results.graphic_draft.discardUnadded'),
        Operation('results.graphic_edit.colormap_check', FAMILY, _colormap_check,
                  (Param('values', 'object', description='{use_custom_range: bool, custom_range_min: text, '
                                                         'custom_range_max: text, log_scale: bool, '
                                                         'number_of_levels: text}'),),
                  result='array', errors=('validation_failed',), needs_case=False,
                  description='query: the colour-map dialog\'s refusals of these values ([] = accepted; the '
                              'first is what OK shows)', source='view.results.graphics.colormap_dialog._valid'),
        Operation('results.graphic_edit.colormap_default_get', FAMILY, colormap_default_get, (_FIELD,),
                  result='object', errors=('validation_failed',), needs_case=False,
                  description='query: the default colour map stored for a field, or null',
                  source='base.render.colormap_defaults.defaultFor'),
        Operation('results.graphic_edit.colormap_default_set', FAMILY, colormap_default_set,
                  (_FIELD, Param('entry', 'object', description='{scheme, useCustomColorScheme, customMinColor '
                                                               '#rrggbb, customMaxColor #rrggbb, reverse, '
                                                               'imported?, importedName?}')),
                  result='boolean', errors=('validation_failed',), needs_case=False, writes=True,
                  description='edit: "Save as field default" (the user\'s colormap_defaults.json). '
                              'False: not written', source='base.render.colormap_defaults.saveDefault'),
        Operation('results.graphic_edit.colormap_default_clear', FAMILY, colormap_default_clear, (_FIELD,),
                  result='boolean', errors=('validation_failed',), needs_case=False, writes=True,
                  description='edit: "Forget default". False: the field had none',
                  source='base.render.colormap_defaults.clearDefault'),
        Operation('results.graphic_edit.colormap_export', FAMILY, colormap_export,
                  (Param('path', 'string', kind='path_out', description='the .json file written'),
                   Param('points', 'array', description='[[t 0..1, "#rrggbb"], ...] (two or more)',
                         schema={'type': 'array', 'minItems': 2,
                                 'items': {'type': 'array', 'minItems': 2, 'maxItems': 2,
                                           'prefixItems': [{'type': 'number'}, {'type': 'string'}]}}),
                   Param('name', 'string', required=False, default='',
                         description='the preset Name written into the file; blank: the default name'),
                   Param('opacity', 'string', required=False, default='',
                         description='the opacity text of the dialog ("0.5" or "0:0.1, 1:1"; empty: opaque)')),
                  result='object', errors=('validation_failed', 'execution_failed'), needs_case=False,
                  paths_declared=True,
                  description='action: write the control points as a ParaView colour-map preset. '
                              'Result {path, points}',
                  source='view.results.graphics.colormap_extras.ColormapExtras.exportTo'),
        Operation('results.graphic_edit.colormap_import', FAMILY, colormap_import,
                  (_GRAPHIC, Param('path', 'string', kind='path', description='the ParaView colour-map preset '
                                                                              '(.json)')),
                  result='object', errors=_ERRS + ('execution_failed',), writes=True, transaction='layer',
                  long_running=True, paths_declared=True, needs_case=True,
                  description='edit: Import ParaView Colour Map -- the preset RGBPoints and Name stored on the '
                              'graphic (persisted, redrawn). Result {id, name, values}',
                  source='view.results.graphics.graphic_view.VisualReportView._importColormap'),
        Operation('results.graphic_edit.get', FAMILY, get, (_GRAPHIC,),
                  result='object', errors=_ERRS,
                  description='query: the stored values of a graphic {id, values, render_options, items}',
                  needs_case=True, source=_SRC + '.Graphic.toElement'),
    ]

# Control names: the colour-map editor's cmapFontFamily is the render option of
# the colour bar's font family; the particles panel's trackStyle is
# ``particles.trackStyle``; the scenes tool's results.scenes.tool.mirrorNormal.x,
# .y, .z (mirror plane normal) are ``repeats.mirrorNormal``.
