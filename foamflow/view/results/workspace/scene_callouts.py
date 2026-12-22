#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""P4 SCN-12: arrow / callout annotations and font control for the scene.

Both live in the graphic's ``renderOptions['annotations']`` JSON next to the
texts, ruler and logo the Annotations group already writes:

* ``arrows``: ``[{'from': [x, y], 'to': [x, y], 'text': str}]`` in fractions
  of the view (0..1, origin bottom-left).  An arrow is drawn from ``from`` to
  ``to`` with its head at ``to``; ``text`` is the callout label at the tail.
* ``font``: ``{'family': 'Arial'|'Courier'|'Times', 'bold': bool,
  'italic': bool, 'color': '#rrggbb'}`` for every annotation text and label.

``apply(sceneManager, data)`` is called at the end of
``scene_tools.applyAnnotations`` (live edit and restore on reopen).
"""
from __future__ import annotations

import logging
import math

logger = logging.getLogger(__name__)

FAMILIES = ('Arial', 'Courier', 'Times')
DEFAULT_FONT = {'family': 'Arial', 'bold': False, 'italic': False, 'color': ''}   # '': black or white, whichever shows on the background
ARROW_FORMAT = 'x1,y1 -> x2,y2 | label; next arrow ...  (0..1 of the view)'


# ---------------------------------------------------------------------- #
# text format
def _pair(text):
    parts = [p.strip() for p in str(text).split(',')]
    if len(parts) != 2:
        return None
    try:
        x, y = float(parts[0]), float(parts[1])
    except ValueError:
        return None
    if not (math.isfinite(x) and math.isfinite(y)):
        return None
    return [min(1.0, max(0.0, x)), min(1.0, max(0.0, y))]


def parseArrowLines(text: str) -> list:
    """``x1,y1 -> x2,y2 | label`` per line; malformed lines are skipped."""
    out = []
    for line in str(text or '').replace(';', '\n').splitlines():
        line = line.strip()
        if not line:
            continue
        head, _sep, label = line.partition('|')
        a, sep, b = head.partition('->')
        if not sep:
            continue
        p, q = _pair(a), _pair(b)
        if p is None or q is None:
            continue
        out.append({'from': p, 'to': q, 'text': label.strip()})
    return out


def _num(v) -> str:
    return f'{float(v):g}'


def formatArrowLines(arrows) -> str:
    lines = []
    for a in arrows or ():
        try:
            line = (f"{_num(a['from'][0])},{_num(a['from'][1])} -> "
                    f"{_num(a['to'][0])},{_num(a['to'][1])}")
        except (KeyError, IndexError, TypeError, ValueError):
            continue
        if a.get('text'):
            line += f" | {a['text']}"
        lines.append(line)
    return '; '.join(lines)


def fontSettings(data) -> dict:
    font = dict(DEFAULT_FONT)
    raw = data.get('font') if isinstance(data, dict) else None
    if isinstance(raw, dict):
        if raw.get('family') in FAMILIES:
            font['family'] = raw['family']
        font['bold'] = bool(raw.get('bold'))
        font['italic'] = bool(raw.get('italic'))
        colour = str(raw.get('color') or '')
        if len(colour) == 7 and colour.startswith('#'):
            font['color'] = colour.lower()
    return font


def _rgb(hexColour: str):
    hexColour = hexColour or '#ffffff'
    h = hexColour.lstrip('#')
    return tuple(int(h[i:i + 2], 16) / 255.0 for i in (0, 2, 4))


# ---------------------------------------------------------------------- #
# VTK
def styleText(prop, font: dict) -> None:
    family = font['family']
    {'Arial': prop.SetFontFamilyToArial, 'Courier': prop.SetFontFamilyToCourier,
     'Times': prop.SetFontFamilyToTimes}[family]()
    prop.SetBold(1 if font['bold'] else 0)
    prop.SetItalic(1 if font['italic'] else 0)
    prop.SetColor(*_rgb(font['color']))


def _renderer(sceneManager):
    r = getattr(sceneManager, 'renderer', None)
    return r() if callable(r) else getattr(sceneManager, '_renderer', None)


def clear(sceneManager) -> None:
    renderer = _renderer(sceneManager)
    for actor in getattr(sceneManager, '_calloutActors', ()) or ():
        if renderer is not None:
            renderer.RemoveViewProp(actor)
    _followBackground(sceneManager, renderer, False)
    sceneManager._calloutActors = []


def apply(sceneManager, data) -> list:
    """Style the texts and (re)draw the arrows; returns the arrow actors."""
    from vtkmodules.vtkRenderingAnnotation import vtkLeaderActor2D
    from vtkmodules.vtkRenderingCore import vtkTextActor
    data = data if isinstance(data, dict) else {}
    font = fontSettings(data)
    for actor in (getattr(sceneManager, '_textAnnotations', {}) or {}).values():
        styleText(actor.GetTextProperty(), font)
    clear(sceneManager)
    renderer = _renderer(sceneManager)
    if renderer is None:
        return []
    _followBackground(sceneManager, renderer, not font['color'])
    made = []
    for a in data.get('arrows', []) or []:
        try:
            p, q = _pair(f"{a['from'][0]},{a['from'][1]}"), _pair(f"{a['to'][0]},{a['to'][1]}")
        except (KeyError, IndexError, TypeError):
            continue
        if p is None or q is None:
            continue
        leader = vtkLeaderActor2D()
        leader.GetPositionCoordinate().SetCoordinateSystemToNormalizedViewport()
        leader.GetPositionCoordinate().SetValue(p[0], p[1])
        leader.GetPosition2Coordinate().SetCoordinateSystemToNormalizedViewport()
        leader.GetPosition2Coordinate().SetValue(q[0], q[1])
        leader.SetArrowPlacementToPoint2()
        leader.SetArrowStyleToFilled()
        leader.GetProperty().SetColor(*_rgb(font['color']))
        leader.GetProperty().SetLineWidth(2)
        renderer.AddViewProp(leader)
        made.append(leader)
        if a.get('text'):
            label = vtkTextActor()
            label.SetInput(str(a['text']))
            label.GetPositionCoordinate().SetCoordinateSystemToNormalizedViewport()
            label.SetPosition(p[0], p[1])
            prop = label.GetTextProperty()
            prop.SetFontSize(16)
            styleText(prop, font)
            # the label sits on the tail's side away from the head
            prop.SetJustificationToRight() if q[0] >= p[0] else prop.SetJustificationToLeft()
            prop.SetVerticalJustificationToTop() if q[1] >= p[1] else prop.SetVerticalJustificationToBottom()
            renderer.AddViewProp(label)
            made.append(label)
    sceneManager._calloutActors = made
    return made


def applySafely(sceneManager, data) -> None:
    try:
        apply(sceneManager, data)
    except Exception:                                   # noqa: BLE001
        logger.debug('callouts not applied', exc_info=True)


# ---------------------------------------------------------------------- #
# Scenes page controls
def install(page, form) -> None:
    """Add Arrows + Font rows to the Annotations group form."""
    from PySide6.QtWidgets import (QCheckBox, QComboBox, QHBoxLayout, QLineEdit,
                                   QPushButton, QWidget)
    tr = page.tr
    page._arrowText = page._reg('arrowText', QLineEdit())
    page._arrowText.setPlaceholderText('0.2,0.2 -> 0.45,0.5 | inlet')
    page._arrowText.setToolTip(tr('Arrows with a callout label at the tail'))
    page._arrowText.textEdited.connect(
        lambda _t: None if page._syncing else page._later('arrows', page._writeAnnotations))
    form.addRow(tr('Arrows'), page._arrowText)
    form.addRow(tr('Arrow format'), page._info('arrowFormat', tr(ARROW_FORMAT)))
    from foamflow.view.widgets.narrow_widgets import wrapRow
    page._fontFamily = page._reg('fontFamily', QComboBox())
    for fam in FAMILIES:
        page._fontFamily.addItem(tr(fam), fam)
    page._fontBold = page._reg('fontBold', QCheckBox(tr('Bold')))
    page._fontItalic = page._reg('fontItalic', QCheckBox(tr('Italic')))
    from foamflow.view.widgets.colour_field import ColourSwatch, hexFieldFor
    page._fontColour = page._reg('fontColour', ColourSwatch('', '#ffffff',
                                                            showText=False))
    page._fontColour.setToolTip(tr('Text and arrow colour'))
    page._fontColour.setFixedWidth(36)
    page._fontHex = '#ffffff'
    page._fontAuto = page._reg('fontAuto', QCheckBox(tr('Colour follows the background')))
    page._fontAuto.setChecked(True)
    page._fontAuto.toggled.connect(lambda _on: page._writeAnnotations())
    row = wrapRow([page._fontFamily, page._fontBold, page._fontItalic, page._fontAuto, page._fontColour,
                   hexFieldFor(page._fontColour)],
                  spacing=6)         # wraps in the 350 px sheet
    page._fontFamily.currentIndexChanged.connect(lambda _i: page._writeAnnotations())
    page._fontBold.toggled.connect(lambda _on: page._writeAnnotations())
    page._fontItalic.toggled.connect(lambda _on: page._writeAnnotations())
    page._fontColour.colorChanged.connect(lambda c: _pickColour(page, c))
    form.addRow(tr('Font'), row)
    _paint(page)


def _paint(page) -> None:
    from PySide6.QtGui import QColor
    page._fontColour.showColor(QColor(page._fontHex))   # showing stored state is not a pick


def _pickColour(page, colour) -> None:
    page._fontHex = colour.name().lower()
    held = page._fontAuto.blockSignals(True)
    page._fontAuto.setChecked(False)            # a colour of one's own is kept on every background
    page._fontAuto.blockSignals(held)
    _paint(page)
    page._writeAnnotations()


def writePayload(page, data: dict) -> dict:
    if getattr(page, '_arrowText', None) is None:
        return data
    from foamflow.view.results.workspace.scene_notes import noteArrows
    data['arrows'] = noteArrows(page)
    data['font'] = {'family': page._fontFamily.currentData(),
                    'bold': page._fontBold.isChecked(),
                    'italic': page._fontItalic.isChecked(),
                    'color': '' if page._fontAuto.isChecked() else page._fontHex}
    return data


def sync(page, data: dict) -> None:
    """Restore the controls (the page's _syncing guard is already set)."""
    if getattr(page, '_arrowText', None) is None:
        return
    page._arrowText.setText(formatArrowLines(data.get('arrows', [])))
    font = fontSettings(data)
    page._fontFamily.setCurrentIndex(max(0, page._fontFamily.findData(font['family'])))
    page._fontBold.setChecked(font['bold'])
    page._fontItalic.setChecked(font['italic'])
    page._fontAuto.setChecked(not font['color'])
    page._fontHex = font['color'] or page._fontHex
    _paint(page)
    if getattr(page, '_notes', None) is not None:
        page._notes.load(data.get('texts'), data.get('arrows'))


# ---------------------------------------------------------------------- #
# RG-106 (R11.26): notes without a colour of their own are black on a light
# background and white on a dark one, on the screen and on white paper alike.
def _followBackground(sceneManager, renderer, on: bool) -> None:
    tag = getattr(sceneManager, '_calloutColourTag', None)
    if tag is not None and renderer is not None:
        renderer.RemoveObserver(tag)
    sceneManager._calloutColourTag = None
    if not on or renderer is None or not hasattr(renderer, 'AddObserver'):
        return
    sceneManager._calloutColourTag = renderer.AddObserver('StartEvent', lambda *_: recolour(sceneManager, renderer))


def recolour(sceneManager, renderer) -> None:
    from foamflow.base.render.scale_ruler import contrastOf
    colour = contrastOf(renderer)
    for actor in list((getattr(sceneManager, '_textAnnotations', {}) or {}).values()) + list(
            getattr(sceneManager, '_calloutActors', ()) or ()):
        prop = actor.GetTextProperty() if hasattr(actor, 'GetTextProperty') else actor.GetProperty()
        if tuple(prop.GetColor()) != colour:
            prop.SetColor(*colour)
