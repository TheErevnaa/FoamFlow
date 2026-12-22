#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""The details of a surface and of a graphic on the Results page, in plain words (R11.26).

* RG-134: a surface's card showed stored text ("Field Component: 1", ids, ``{"field": ...}``); each kind has its own
  lines here, and the card is written again after every save.
* RG-133: a surface just made is shown.
* RG-135: a graphic of the field its iso-surface was made from has one colour; the card says why.

Installed at the end of results_workspace_page.py, so no line of that module moves (FF-H712).
"""
from __future__ import annotations

import logging

from PySide6.QtCore import QCoreApplication

logger = logging.getLogger(__name__)

_METHODS = {'expr': 'Expression', 'czone': 'Cell zone', 'set': 'Cell set', 'box': 'Box', 'spline': 'Spline',
            'poly': 'Straight segments', 'arc': 'Arc', 'edge': 'Edges of a boundary'}
_CHOICES = {'auto': 'Spread evenly', 'range': 'From, to', 'spacing': 'Fixed spacing', 'cylinder': 'Cylinder',
            'cone': 'Cone', 'both': 'Both ways', 'forward': 'Forward', 'backward': 'Backward'}


def _tr(text: str) -> str:
    return QCoreApplication.translate('SurfaceDetails', text)


def number(value) -> str:
    """A number in six digits; yes or no; anything else as it is."""
    if isinstance(value, bool):
        return _tr('Yes') if value else _tr('No')
    try:
        return f'{float(value) + 0.0:.6g}'
    except (TypeError, ValueError):
        return str(value)


def numbers(values) -> str:
    return ', '.join(number(v) for v in values)


def fieldText(field, component=None) -> str:
    """``Velocity, X`` for a field and its component; the component of a scalar says nothing."""
    from foamflow.base.constants import FieldType, VectorComponent
    if field is None:
        return '-'
    text = field.text
    if component is None or field.type != FieldType.VECTOR:
        return text
    component = VectorComponent(component)
    word = _tr('magnitude') if component is VectorComponent.MAGNITUDE else component.name
    return f'{text}, {word}'


def _storedField(ref):
    from foamflow.base.constants import FieldCategory
    from foamflow.base.field import getFieldInstance
    if not isinstance(ref, dict):
        return None
    try:
        return getFieldInstance(FieldCategory(ref['category']), ref['codeName'])
    except Exception:       # noqa: BLE001 - a field this case does not have
        logger.debug('surface details: unknown field %s', ref, exc_info=True)
        return None


def _names(uuids) -> str:
    from foamflow.base.scaffold.scaffolds_db import ScaffoldsDB
    found = [ScaffoldsDB().findScaffold(uid) for uid in uuids]
    return ', '.join(s.name if s is not None else _tr('(deleted surface)') for s in found) or '-'


def _derived(scaffold) -> list:
    p, op, rows = scaffold.param, scaffold.operation, []
    uuids = scaffold.sourceUuids()
    if uuids:
        title = {'merge': _tr('Surfaces'), 'streamline': _tr('Seeds from')}.get(op, _tr('Parent surface'))
        rows.append((title, _names(uuids)))
    if op in ('slices', 'surfaceSlice'):
        rows += [(_tr('Origin'), numbers(p('origin'))), (_tr('Normal'), numbers(p('normal'))),
                 (_tr('Planes'), number(p('count')))]
        mode = p('mode') if op == 'slices' else 'spacing'
        if op == 'slices':
            rows.append((_tr('Placed'), _tr(_CHOICES.get(mode, str(mode)))))
        if mode == 'range':
            rows.append((_tr('From, to'), f'{number(p("start"))} m, {number(p("end"))} m'))
        elif mode == 'spacing':
            rows.append((_tr('Spacing'), f'{number(p("spacing"))} m'))
    elif op == 'implicit':
        cone = p('shape') == 'cone'
        rows += [(_tr('Shape'), _tr(_CHOICES.get(p('shape'), str(p('shape'))))),
                 (_tr('Centre'), numbers(p('centre'))), (_tr('Axis'), numbers(p('axis'))),
                 (_tr('Half-angle'), f'{number(p("angle"))}°') if cone else
                 (_tr('Radius'), f'{number(p("radius"))} m')]
    elif op == 'surfaceThreshold':
        rows += [(_tr('Field'), fieldText(_storedField(p('field')), p('component'))),
                 (_tr('Kept'), f'{number(p("lo"))} – {number(p("hi"))}')]
    elif op in ('wallOffset', 'wallLayer'):
        rows.append((_tr('Walls'), ', '.join(str(n) for n in p('patches') or ()) or '-'))
        rows.append((_tr('Distance'), f'{number(p("distance"))} m') if op == 'wallOffset' else
                    (_tr('Cell layers'), number(p('layers'))))
    elif op == 'streamline':
        length = float(p('maxLength') or 0)
        rows += [(_tr('Field'), fieldText(_storedField(p('field')))),
                 (_tr('Direction'), _tr(_CHOICES.get(p('direction'), str(p('direction'))))),
                 (_tr('Maximum length'), f'{number(length)} m' if length else _tr('Automatic')),
                 (_tr('Seeds at most'), number(p('maxSeeds')))]
    elif op == 'resample':
        rows.append((_tr('Grid points'), ' × '.join(str(d) for d in p('dims'))))
        if p('bounded'):
            rows += [(_tr('Box from'), numbers(p('bmin'))), (_tr('Box to'), numbers(p('bmax')))]
    return rows


def rowsOf(scaffold):
    """[(label, text)] for the kinds whose stored fields do not read by themselves; None for the others."""
    kind = type(scaffold).__name__
    if kind == 'DerivedScaffold':
        return _derived(scaffold) if hasattr(scaffold, 'param') else None
    if kind == 'IsoSurface':
        rows = [(_tr('Field'), fieldText(scaffold.field, scaffold.fieldComponent)),
                (_tr('Values'), ', '.join(number(v) for v in str(scaffold.isoValues).replace(',', ' ').split()))]
        if int(scaffold.surfacePerValue) > 1:
            rows += [(_tr('Surfaces per value'), number(scaffold.surfacePerValue)),
                     (_tr('Spacing'), number(scaffold.spacing))]
        return rows
    if kind == 'IsoClip':
        return [(_tr('Field'), fieldText(scaffold.field, scaffold.fieldComponent)),
                (_tr('Kept'), f'{number(scaffold.minValue)} – {number(scaffold.maxValue)}')]
    if kind == 'RegionScaffold':
        rows = [(_tr('Made from'), _tr(_METHODS.get(scaffold.method, scaffold.method)))]
        if scaffold.method == 'box':
            rows += [(_tr('Box from'), numbers(getattr(scaffold, f'boxMin{a}') for a in 'XYZ')),
                     (_tr('Box to'), numbers(getattr(scaffold, f'boxMax{a}') for a in 'XYZ'))]
        else:
            key = {'expr': 'expression', 'czone': 'zoneName', 'set': 'setName'}.get(scaffold.method)
            if key:
                rows.append((_tr('Cells'), getattr(scaffold, key) or '-'))
        return rows
    if kind == 'CurveScaffold':
        rows = [(_tr('Made from'), _tr(_METHODS.get(scaffold.method, scaffold.method)))]
        if scaffold.method == 'edge':
            rows += [(_tr('Boundary'), scaffold.patch or '-'), (_tr('Feature angle'), f'{number(scaffold.featureAngle)}°')]
        else:
            rows.append((_tr('Points'), '; '.join(p.strip() for p in str(scaffold.points).split(';') if p.strip()) or '-'))
        return rows + [(_tr('Samples along it'), number(scaffold.numberOfSamples))]
    if kind == 'BoundaryScaffold':
        from foamflow.coredb.boundary_db import BoundaryDB
        names = []
        for bcid in scaffold.boundaries:
            try:
                names.append(BoundaryDB.getBoundaryText(bcid))
            except Exception:       # noqa: BLE001 - the boundary is gone
                names.append(_tr('(deleted boundary)'))
        return [(_tr('Boundaries'), ', '.join(names) or '-')]
    return None


def drawn(item) -> bool:
    """A display item with anything on screen: its surface, arrows or lines (RG-64)."""
    return bool(getattr(item, 'visibility', False) or getattr(item, 'vectorsOn', False)
                or getattr(item, 'streamlinesOn', False))


def constantOn(graphic) -> list:
    """The iso-surfaces of ``graphic`` that were made from the very field it shows (RG-135)."""
    from foamflow.base.constants import FieldType
    from foamflow.base.scaffold.scaffolds_db import ScaffoldsDB
    field, names = getattr(graphic, 'field', None), []
    for uid in getattr(graphic, 'displayItems', None) or {}:
        scaffold = ScaffoldsDB().findScaffold(uid)
        if type(scaffold).__name__ != 'IsoSurface' or field is None or scaffold.field != field:
            continue
        if field.type != FieldType.VECTOR or scaffold.fieldComponent == getattr(graphic, 'fieldComponent', None):
            names.append(scaffold.name)
    return names


def install(page) -> None:
    Page = page.ResultsWorkspacePage

    plainRows = page.SurfacePanel._surfaceRows

    def _surfaceRows(self, scaffold):
        try:
            rows = rowsOf(scaffold)
        except Exception:       # noqa: BLE001 - half-stored inputs: the lines as stored
            logger.debug('surface details', exc_info=True)
            rows = None
        return plainRows(self, scaffold) if rows is None else rows

    page.SurfacePanel._surfaceRows = _surfaceRows

    plainBind = page.GraphicsObjectPanel.bind

    def bind(self, ref):
        plainBind(self, ref)
        names = constantOn(ref.payload)
        if names:
            note = self.tr('One colour on {0}: this field has the same value all over that surface. Choose another '
                           'field to see a pattern.').format(', '.join(names))
            self._summary.setText(f'{self._summary.text()}<br>{note}')

    page.GraphicsObjectPanel.bind = bind

    plainEditor = Page._inlineSurfaceEditor

    def _inlineSurfaceEditor(self, target):
        picker = getattr(self, '_pickToSelect', None)
        if picker is not None:
            picker._putAwayHandles()        # the window brings its own
        done = plainEditor(self, target)
        editor = getattr(self, '_surfaceEditor', None)
        if editor is not None and getattr(editor, '_isNew', False):
            editor.saved.connect(lambda saved: showNew(self, getattr(saved, 'uuid', None)))
        return done

    Page._inlineSurfaceEditor = _inlineSurfaceEditor

    plainCreated = Page._commitScaffoldCreated

    async def _commitScaffoldCreated(self, scaffold):
        await plainCreated(self, scaffold)
        showNew(self, scaffold.uuid)

    Page._commitScaffoldCreated = _commitScaffoldCreated


def showNew(page, uid) -> None:
    """RG-133: the surface ``uid``, just made, is on the view (its eye was off)."""
    from .results_object import ResultsCategory
    ref = next((r for r in page._tree.refs(ResultsCategory.SURFACES) if r.uid == uid), None)
    if ref is not None:
        page.visibilityModel().setVisible(ref, True)
