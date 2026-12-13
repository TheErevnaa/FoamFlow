# -*- coding: utf-8 -*-
"""GW.6 lane E1 (widget audit 2026-12-07, owner approved): the graphic editor's tabs regrouped.

Decisions results_ws/01..21 (contour, vectors, pathlines, mesh tabs).  The tab
builders in ``graphic_editor.py`` are untouched (their lines are cited by the
defect register, FF-H712); this pass runs after a whole editor is built and
only MOVES rows: the same label widget, the same field widget, the same
``when=`` condition, into the order and groups the decisions describe.  A row
may move to another tab (Colour mode to Colour > Colour by; the contour lines
rows to Levels; the Pulse rows to Style; the export buttons to Integration).
Every field keeps its objectName and the panel save path that reads it; a
hidden row keeps its value, loads and saves exactly as before.

Added visibility rules (progressive disclosure, "hidden until enabled") are
extra conditions on rows, driven by the same widgets the save path reads.
"""
from __future__ import annotations

import logging
from typing import Callable, Optional; from foamflow.view.widgets.layout_items import layoutAt, widgetAt  # noqa: E702

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (QAbstractButton, QAbstractSpinBox, QBoxLayout, QComboBox, QFormLayout,
                               QGridLayout, QHBoxLayout, QLabel, QLineEdit, QListWidget, QVBoxLayout,
                               QWidget)

from .graphic_editor_forms import EditorForm, _watch

logger = logging.getLogger(__name__)

SECTION_NAME = 'results.graphicEditor.section'
_ARROWS = ('▾ ', '▸ ')

#: sections closed by default (each opens by itself when it holds a non-default choice)
COLLAPSED_BY_DEFAULT = ('More map options', 'Out-of-range colours', 'Text and box', 'Advanced')
#: (tab, section) keys this session has already given their default state
_SEEDED: set = set()


# --------------------------------------------------------------------------- #
# the row model
class Row:
    """One row of an EditorForm, taken out of its layout."""

    def __init__(self, tab, section, text, label, field, isSection=False):
        self.tab = tab                  # the tab title the row came from
        self.section = section          # the section title it sat under ('' = none)
        self.text = text                # its label text
        self.label = label              # the QLabel (None for a spanning row)
        self.field = field              # the field widget (the QLabel for a section)
        self.isSection = isSection
        self.conds: list[Callable[[], bool]] = []
        self.textFn = None              # EditorForm.info with a computed text
        self.indent = False

    def key(self) -> str:
        if self.isSection:          # never collides with a row labelled like its heading
            return f'{self.tab}:§{self.section}'
        return f'{self.tab}:{self.section}/{self.text}'


def _title(label: QLabel) -> str:
    text = label.text()
    for arrow in _ARROWS:
        if text.startswith(arrow):
            return text[len(arrow):]
    return text


def takeRows(title: str, form: EditorForm) -> list[Row]:
    """Remove every row of ``form`` (widgets kept) and return them in order."""
    lay: QFormLayout = form._form
    conds: dict[int, list] = {}
    for w, when in form._conditional:
        conds.setdefault(id(w), []).append(when)
    texts = {id(w): fn for w, fn in getattr(form, '_texts', [])}
    rows, section = [], ''
    while lay.rowCount():
        span = lay.itemAt(0, QFormLayout.ItemRole.SpanningRole)
        lab = lay.itemAt(0, QFormLayout.ItemRole.LabelRole)
        fld = lay.itemAt(0, QFormLayout.ItemRole.FieldRole)
        spanW = span.widget() if span is not None else None
        labW = lab.widget() if lab is not None else None
        fldW = fld.widget() if fld is not None else None
        lay.takeRow(0)
        if isinstance(spanW, QLabel) and spanW.objectName().startswith(SECTION_NAME):
            section = _title(spanW)
            row = Row(title, section, section, None, spanW, isSection=True)
        else:
            field = fldW or spanW
            text = labW.text() if isinstance(labW, QLabel) else ''
            row = Row(title, section, text, labW if isinstance(labW, QLabel) else None, field)
        if row.field is not None:
            row.conds = list(conds.get(id(row.field), []))
            row.textFn = texts.get(id(row.field))
        rows.append(row)
    form._conditional = []
    form._texts = []
    return rows


class Pool:
    """Every row of every tab, addressed by ``Tab:Section/Label`` (``#n`` for repeats)
    or ``obj:<field objectName>``."""

    def __init__(self):
        self.rows: list[Row] = []
        self._byKey: dict[str, Row] = {}
        self.used: set = set()

    def add(self, rows):
        for row in rows:
            self.rows.append(row)
            key, n = row.key(), 2
            while key in self._byKey:
                key = f'{row.key()}#{n}'
                n += 1
            self._byKey[key] = row

    def get(self, key: str, tab: str) -> Optional[Row]:
        if key.startswith('obj:'):
            name = key[4:]
            for row in self.rows:
                if row.field is not None and row.field.objectName() == name and id(row) not in self.used:
                    return row
            return None
        if ':' not in key.split('/')[0]:
            key = f'{tab}:{key}'
        row = self._byKey.get(key)
        return row if row is not None and id(row) not in self.used else None

    def take(self, key: str, tab: str) -> Optional[Row]:
        row = self.get(key, tab)
        if row is not None:
            self.used.add(id(row))
        return row


# --------------------------------------------------------------------------- #
# spec items
def S(title, **opts):
    return ('S', title, opts)


def R(key, **opts):
    return ('R', key, opts)


def N(text, **opts):
    return ('N', text, opts)


def _sectionLabel(form: EditorForm, title: str) -> QLabel:
    label = QLabel(form.tr(title), form)
    label.setObjectName(f'{SECTION_NAME}.{form.objectName()}')
    font = QFont(label.font())
    font.setBold(True)
    label.setFont(font)
    return label


def _watchAll(widget: QWidget, slot) -> None:
    _watch(widget, slot)
    for child in widget.findChildren(QWidget):
        if isinstance(child, (QComboBox, QAbstractButton, QAbstractSpinBox, QLineEdit, QListWidget)):
            _watch(child, slot)


def _place(form: EditorForm, title: str, entries: list, pool: Pool, sectionsOld: dict) -> list:
    """Lay ``entries`` (spec items resolved to rows / sections) into ``form``."""
    placed = []
    for kind, value, opts in entries:
        if kind == 'S':
            label = sectionsOld.pop(value, None)
            if label is None:
                label = _sectionLabel(form, value)
            row = Row(title, value, value, None, label, isSection=True)
            row.opts = opts
            placed.append(row)
        elif kind == 'N':
            note = QLabel(form.tr(value), form)
            note.setObjectName(opts.get('name', f'results.graphicEditor.note.{form.objectName()}'))
            note.setWordWrap(True)
            note.setProperty('role', 'caption')
            row = Row(title, '', '', None, note)
            if opts.get('when') is not None:
                row.conds.append(opts['when'])
            row.opts = opts
            placed.append(row)
        else:
            row = pool.take(value, title)
            if row is None:
                continue
            if opts.get('label') is not None and row.label is not None:
                row.label.setText(form.tr(opts['label']))
                row.text = opts['label']
            if 'when' in opts:
                row.conds = [opts['when']]
            if opts.get('also') is not None:
                row.conds.append(opts['also'])
            if opts.get('indent'):
                row.indent = True
            row.opts = opts
            placed.append(row)
    return placed


def _relayout(form: EditorForm, title: str, rows: list, aliases: dict) -> None:
    lay: QFormLayout = form._form
    section = None
    sectionRows: dict = {}
    for row in rows:
        if row.isSection:
            lay.addRow(row.field)
            row.field.setVisible(True)
            section = row
            sectionRows[id(row)] = []
            continue
        if row.field is None:
            continue
        if row.label is not None:
            row.label.setIndent(14 if row.indent else -1)
            lay.addRow(row.label, row.field)
        else:
            lay.addRow(row.field)
        if row.tab != title:
            _watchAll(row.field, form.changed.emit)
        if row.conds:
            conds = list(row.conds)
            form._conditional.append((row.field, lambda c=conds: all(_safe(x) for x in c)))
        if row.textFn is not None:
            form._texts.append((row.field, row.textFn))
        if section is not None:
            sectionRows[id(section)].append(row)
    # a section shows while any of its rows' own conditions holds (or always, when none has one)
    for row in rows:
        if not row.isSection:
            continue
        members = sectionRows.get(id(row), [])
        gate = getattr(row, 'opts', {}).get('gate')
        if not members and gate is None:
            continue
        condsList = [list(m.conds) for m in members]

        def shown(cl=condsList, g=gate):
            if g is not None and not _safe(g):
                return False
            return not cl or any(all(_safe(x) for x in c) for c in cl)
        form._conditional.append((row.field, shown))
    labels = {}
    for row in rows:
        if not row.isSection and row.field is not None:
            labels.setdefault(row.text, row.field)
    for old, field in aliases.items():
        labels.setdefault(old, field)
    form._labels = labels


def _safe(fn) -> bool:
    try:
        return bool(fn())
    except Exception:
        return True


# --------------------------------------------------------------------------- #
# small widget transforms
def captions(row: Optional[Row], texts) -> None:
    """Put a caption QLabel before each widget of a side-by-side row (``texts`` in order)."""
    if row is None or row.field is None or row.field.layout() is None:
        return
    lay = row.field.layout()
    widgets = [widgetAt(lay, i) for i in range(lay.count()) if widgetAt(lay, i) is not None]
    for widget, text in zip(widgets, texts):
        if not text:
            continue
        cap = QLabel(row.field.tr(text), row.field)
        cap.setObjectName(f'{widget.objectName() or "field"}_caption')
        cap.setProperty('role', 'caption')
        lay.insertWidget(lay.indexOf(widget), cap)


def captionAfter(row: Optional[Row], text: str) -> None:
    """Wrap a single-widget row's field with a caption under it (the field keeps its row)."""
    if row is None or row.field is None or not text:
        return
    field = row.field
    host = QWidget(field.parentWidget())
    host.setObjectName(f'{field.objectName() or "field"}_withCaption')
    h = QVBoxLayout(host)          # the caption under the field: the 420 px column has no room beside it
    h.setContentsMargins(0, 0, 0, 0)
    h.setSpacing(0)
    h.addWidget(field)
    cap = QLabel(host.tr(text), host)
    cap.setObjectName(f'{field.objectName() or "field"}_caption')
    cap.setProperty('role', 'caption')
    cap.setWordWrap(True)
    h.addWidget(cap)
    field.setVisible(True)
    row.field = host


def stackVertically(row: Optional[Row], rows: int = 6, hint: str = '') -> None:
    """A surfaces list with its Select… button UNDER it, a fixed 5-6 row height and an
    empty-state hint."""
    if row is None or row.field is None:
        return
    lay = row.field.layout()
    if isinstance(lay, QBoxLayout):
        lay.setDirection(QBoxLayout.Direction.TopToBottom)
    lists = [w for w in row.field.findChildren(QListWidget)]
    if not lists:
        return
    lst = lists[0]
    height = lst.fontMetrics().height() + 6
    lst.setFixedHeight(int(height * rows) + 4)
    for i in range(lay.count()):
        w = widgetAt(lay, i)
        if isinstance(w, QAbstractButton):
            lay.setAlignment(w, Qt.AlignmentFlag.AlignLeft)
    if hint:
        note = QLabel(row.field.tr(hint), row.field)
        note.setObjectName('results.graphicEditor.surfacesEmptyHint')
        note.setProperty('role', 'caption')
        lay.insertWidget(lay.indexOf(lst) + 1, note)

        def sync(*_a, n=note, l=lst):
            try:
                n.setVisible(l.count() == 0)
            except RuntimeError:
                pass
        model = lst.model()
        model.rowsInserted.connect(sync)
        model.rowsRemoved.connect(sync)
        model.modelReset.connect(sync)
        sync()


def timeCaptions(row: Optional[Row]) -> None:
    """First / current / Last captions over the time slider's three numbers."""
    if row is None or row.field is None or row.field.property('_gw6Captions'):
        return
    box = row.field
    lay = box.layout()
    if lay is None:
        return
    box.setProperty('_gw6Captions', True)
    caps = QWidget(box)
    caps.setObjectName('results.graphicEditor.timeCaptions')
    h = QHBoxLayout(caps)
    h.setContentsMargins(0, 0, 0, 0)
    for text, align in (('First', Qt.AlignmentFlag.AlignLeft), ('Current', Qt.AlignmentFlag.AlignHCenter),
                        ('Last', Qt.AlignmentFlag.AlignRight)):
        label = QLabel(caps.tr(text), caps)
        label.setProperty('role', 'caption')
        label.setAlignment(align)
        h.addWidget(label, 1)
    lay.insertWidget(0, caps)


def grid2x2(row: Optional[Row]) -> None:
    """The four viewport check boxes in a 2 x 2 grid (420 px column)."""
    if row is None or row.field is None or row.field.layout() is None:
        return
    old = row.field
    boxes = [widgetAt(old.layout(), i) for i in range(old.layout().count())]
    boxes = [b for b in boxes if isinstance(b, QAbstractButton)]
    host = QWidget(old.parentWidget())
    host.setObjectName('results.graphicEditor.viewportGrid')
    grid = QGridLayout(host)
    grid.setContentsMargins(0, 0, 0, 0)
    for i, b in enumerate(boxes):
        grid.addWidget(b, i // 2, i % 2)
        b.setVisible(True)
    old.setParent(None)
    old.deleteLater()
    row.field = host


def oneRow(rows: list, name: str) -> Optional[QWidget]:
    """Several rows' fields side by side in one row (each keeps its own visibility)."""
    fields = [r.field for r in rows if r is not None and r.field is not None]
    if not fields:
        return None
    host = QWidget(fields[0].parentWidget())
    host.setObjectName(name)
    h = QHBoxLayout(host)
    h.setContentsMargins(0, 0, 0, 0)
    for f in fields:
        h.addWidget(f)
    h.addStretch(1)
    return host


# --------------------------------------------------------------------------- #
# the specs (decisions results_ws/01..21)
COLOUR_SPEC = [
    S('Colour map'),
    R('Map and range/Scheme'), R('Map and range/Custom'), R('Map and range/Min · max colour'),
    R('Colour map/Reverse'), R('Map and range/Log scale'),
    R('Levels/Levels'), R('Levels/Banded', label='Discrete bands'),
    R('Colour map/Centre at'),
    S('More map options'),
    R('Colour map/Control points'), R('Colour map/'), R('Colour map/#2'),
    R('Colour map/Opacity function'), R('Colour map/Field default'),
    S('Range'),
    R('Map and range/Range'), R('Map and range/Min · max'), R('Map and range/Now', label='Data now'),
    R('Range options/Visible data'), R('Range options/Lock'), R('Map and range/Clip to range'),
    R('Range options/Link range with'), R('Range options/Values'),
    S('Out-of-range colours'),
    R('Out-of-range colours/Below range'), R('Out-of-range colours/Above range'),
    R('Colour map/No-value colour'),
    S('Legend'),
    R('Legend/Show'), R('Legend/Title'), R('Legend text and box/Units'), R('Legend/Labels'),
    R('Legend text and box/Tick values'), R('Legend text and box/Range labels'),
    R('Range options/Shared legend'), R('Legend/Number format'), R('Legend/Presets'),
    S('Placement'),
    R('Legend/Auto position'), R('Legend/Orientation'), R('Legend/Position'), R('Legend/Place · x, y'),
    R('Legend/Width · height'),
    S('Text and box'),
    R('Legend text and box/Font'), R('Legend text and box/Text colour'),
    R('Legend text and box/Background'), R('Legend text and box/Border'),
]
#: legend rows shown only while "Show the colour legend" is ticked
LEGEND_DETAIL = ('Legend/Title', 'Legend text and box/Units', 'Legend/Labels',
                 'Legend text and box/Tick values', 'Legend text and box/Range labels',
                 'Range options/Shared legend', 'Legend/Number format', 'Legend/Presets',
                 'Legend/Auto position', 'Legend/Orientation', 'Legend/Position', 'Legend/Place · x, y',
                 'Legend/Width · height', 'Legend text and box/Font', 'Legend text and box/Text colour',
                 'Legend text and box/Background', 'Legend text and box/Border')


def displaySpec(kind: str) -> list:
    head = [S('Appearance')]
    if kind == 'mesh':
        head += [R('/Colour', label='Mesh colour'),
                 N('The colour preset sets the Solid colour swatch.', name='results.graphicEditor.meshColourNote'),
                 R('Appearance/Colour mode'), R('Appearance/Solid colour')]
    return head + [
        R('Appearance/Opacity'), R('Appearance/Display mode'), R('Appearance/Edge colour'),
        R('Lighting/Point size'),
        S('Viewports'), R('Viewports/Shown in'), R('Viewports/Window'),
        S('Overlays'),
        R('Feature edges/Feature edges'), R('Feature edges/Feature angle', indent=True),
        R('Feature edges/Edge colour · width', indent=True),
        R('Curvature and normals/Normals'), R('Curvature and normals/Normal length · max', indent=True),
        R('Curvature and normals/Curvature'),
        S('Surface LIC'),
        R('Surface LIC/LIC'), R('Surface LIC/Vector field', indent=True),
        R('Surface LIC/Steps · step size', indent=True), R('Surface LIC/Enhance contrast', indent=True),
        R('Surface LIC/Enhanced LIC', indent=True), R('Surface LIC/LIC intensity', indent=True),
        S('Volume rendering'),
        R('Volume rendering/Volume'), R('Volume rendering/Field', indent=True),
        R('Volume rendering/Resolution', indent=True), R('Volume rendering/Opacity preset', indent=True),
        R('Volume rendering/Opacity function', label='Volume opacity function', indent=True),
        R('Volume rendering/Shading', indent=True),
        S('Culling'), R('Appearance/Cull'),
        S('Lighting'),
        R('Lighting/Ambient'), R('Lighting/Diffuse'), R('Lighting/Shading'), R('Lighting/Specular'),
        R('Lighting/Specular colour'),
        S('Detail'),
        R('Detail/Level of detail'), R('Detail/Max sampling points'), R('Detail/Processors'),
    ]


def filtersSpec(kind: str) -> list:
    spec = [S('Filters'),
            R('Clip/Clip'),
            R('Clip/Origin', indent=True), R('Clip/Normal', indent=True), R('Clip/Bounds min', indent=True),
            R('Clip/Bounds max', indent=True), R('Clip/Radius', indent=True), R('Clip/Options', indent=True),
            R('Clip/Cap', indent=True),
            R('Threshold/Threshold')]
    if kind == 'mesh':
        spec.append(N('May be set by Quality ▸ Only bad cells', name='results.graphicEditor.thresholdNote'))
    spec += [R('Threshold/Field', indent=True), R('Threshold/Min · max', indent=True),
             R('Threshold/Distribution', indent=True),
             R('Warp/Warp'), R('Warp/Field', indent=True), R('Warp/Scale', indent=True)]
    if kind == 'contour':
        # decision 02 / 05: the contour-line rows live on the Levels tab; Style is
        # the same setting as Levels > Mode (mirrored), so its row is not shown
        spec.append(R('Contour lines/Style', when=lambda: False))
    else:
        spec += [S('Advanced'), R('Contour lines/Style'), R('Contour lines/Bands'), R('Contour lines/Labels')]
    return spec


# --------------------------------------------------------------------------- #
# the pass
def regroupEditor(editor) -> None:
    kind = editor._kind
    if kind not in ('contour', 'vectors', 'pathlines', 'mesh') or not editor._forms:
        return
    forms = dict(editor._forms)
    pool = Pool()
    oldSections: dict[str, dict] = {}
    aliasesOld: dict[str, dict] = {}
    for title, form in forms.items():
        # field(label) keeps answering to the label a row was built with, even after a units
        # relabel ('Step size' shown as 'Step size (m)') changed its visible text
        built = dict(getattr(form, '_labels', {}) or {})
        rows = takeRows(title, form)
        oldSections[title] = {r.text: r.field for r in rows if r.isSection}
        aliasesOld[title] = {r.text: r.field for r in rows if not r.isSection and r.field is not None}
        taken = {id(f) for f in aliasesOld[title].values()}   # only rows still laid out (others are freed)
        for label, field in built.items():
            if id(field) in taken:
                aliasesOld[title].setdefault(label, field)
        pool.add(rows)
    spare = None
    if kind == 'pathlines' and editor._panels.get('pathlines') is not None:
        # decision 16: no Pulse tab; its rows go to Style and Integration
        spare = EditorForm('pulse', editor)
        spare.setVisible(False)
        try:
            editor._tabPulse(spare)
        except Exception:
            logger.exception('graphic editor: could not build the pulse rows')
        pulseRows = takeRows('Pulse', spare)
        oldSections['Pulse'] = {r.text: r.field for r in pulseRows if r.isSection}
        pool.add(pulseRows)

    specs = _specs(editor, kind, pool)
    placedAll: dict[str, list] = {}
    for title, form in forms.items():
        spec = specs.get(title)
        placed = _place(form, title, spec, pool, oldSections[title]) if spec is not None else []
        placedAll[title] = placed
    # rows no spec names stay on their own tab, after the rest, under their old heading
    for title, form in forms.items():
        left = [r for r in pool.rows if r.tab == title and id(r) not in pool.used]
        lastSection = None
        for r in left:
            pool.used.add(id(r))
            if r.isSection:
                if not any(x.section == r.text and not x.isSection and id(x) not in pool.used for x in left):
                    continue
                lastSection = r
                r.opts = {}
                placedAll[title].append(r)
            else:
                if r.section and (lastSection is None or lastSection.text != r.section):
                    sec = Row(title, r.section, r.section, None, _sectionLabel(form, r.section), True)
                    sec.opts = {}
                    placedAll[title].append(sec)
                    lastSection = sec
                placedAll[title].append(r)
                logger.debug('graphic editor regroup: %s kept at the end of %s', r.key(), title)
    _rules(editor, kind, placedAll)
    for title, form in forms.items():
        _relayout(form, title, placedAll[title], aliasesOld[title])
    # leftover section labels (a heading whose rows all moved) go
    for title, sections in oldSections.items():
        for label in sections.values():
            if label is not None and label.parent() is not None and not _inLayout(label, forms):
                label.setParent(None)
                label.deleteLater()
    if spare is not None:
        spare.setParent(None)
        spare.deleteLater()
    editor._gw6Placed = placedAll
    _seedCollapsed(editor, placedAll)


def _inLayout(label, forms) -> bool:
    for form in forms.values():
        if form._form.indexOf(label) >= 0:
            return True
    return False


def _find(placed: dict, key: str) -> Optional[Row]:
    tab, rest = key.split(':', 1)
    for rows in placed.values():
        for r in rows:
            if not r.isSection and r.tab == tab and f'{r.section}/{r.text}' == rest:
                return r
    return None


def _findOrig(placed: dict, tab: str, section: str, original: str) -> Optional[Row]:
    for rows in placed.values():
        for r in rows:
            if not r.isSection and r.tab == tab and r.section == section and \
                    getattr(r, 'origText', r.text) == original:
                return r
    return None


def _specs(editor, kind: str, pool: Pool) -> dict:
    # remember the original label text of every row (renames change .text)
    for r in pool.rows:
        r.origText = r.text
    specs = {}
    if kind == 'contour':
        specs['Data'] = [S('Field'), R('/Find field'), R('/Field'), R('/Component'), R('/Values'),
                         S('Surfaces'), R('/On surfaces'), R('/Region'),
                         S('Time'), R('/Time')]
        specs['Levels'] = [S('Levels'),
                           R('/Levels', label='Colour levels'), R('/Mode'),
                           R('Filters:Contour lines/Bands', indent=True),
                           R('Colour:Levels/Banded', label='Discrete bands'),
                           R('/Explicit levels'), R('/Values', indent=True),
                           S('Lines'),
                           R('/Line width'), R('/Line colour'),
                           R('Filters:Contour lines/Labels', label='Inline value labels')]
    if kind == 'vectors':
        specs['Data'] = [R('/Vectors of'), R('/On surfaces'), R('/Region'), R('/Time')]
        specs['Glyphs'] = [S('Shape'), R('/Glyph'), R('/Tip · shaft', label='Arrow geometry'),
                           S('Length'), R('/Scale factor'), R('/Fixed length'), R('/Scale by'),
                           R('/Scale field'),
                           R('Colour:Colour by/Clamp', label='Limit length'),
                           R('Colour:Colour by/Min · max', indent=True),
                           S('Orientation'), R('/Orient by')]
    if kind in ('contour', 'vectors', 'pathlines'):
        head = [S('Colour by')]
        if kind == 'vectors':
            head += [R('Colour by/Colour by'), R('Colour by/Colour'), R('Display:Appearance/Colour mode'),
                     R('Display:Appearance/Solid colour', when=lambda: False)]
        elif kind == 'pathlines':
            head += [R('Colour by/Colour by'), R('Colour by/Field'), R('Display:Appearance/Colour mode'),
                     R('Display:Appearance/Solid colour')]
        else:
            head += [R('Display:Appearance/Colour mode'), R('Display:Appearance/Solid colour')]
        colour = list(COLOUR_SPEC)
        if kind == 'contour':
            colour = [e for e in colour if e[1] not in ('Levels/Levels', 'Levels/Banded')]
        specs['Colour'] = head + colour
        specs['Display'] = displaySpec(kind)
        specs['Filters'] = filtersSpec(kind)
    if kind == 'pathlines':
        specs['Seeds'] = [R('/Seed type'), R('/Release from'), R('/Region'),
                          S('Seed geometry'),
                          R('/Point 1'), R('/Point'), R('/Point 2'), R('/Normal'), R('/Radius'), R('/Grid'),
                          R('/From a rake'),
                          S('Seeds'),
                          R('/Seeds', label='Number of seeds'), R('/Total')]
        specs['Integration'] = [S('Time'), R('/Time'), R('/Release time', indent=True),
                                R('/Time steps', indent=True),
                                S('Extent'), R('obj:results.graphicEditor.streamUnits', label='Length units'),
                                R('obj:stepSize'), R('obj:maxSteps'), R('obj:maxLength'),
                                R('/Direction'), R('/Terminal speed'),
                                S('Integrator'), R('/Method'), R('obj:tolerance'),
                                S('Result'), R('/Last trace'), R('Pulse:Export/Pathlines', label='Export')]
        specs['Style'] = [S('Line'), R('/Style'), R('obj:lineWidth'), R('/Line pattern'), R('/Twist'),
                          R('/Tube radius'), R('/Tube sides'), R('/Radius × field'),
                          R('/Field', indent=True),
                          S('Direction arrows'), R('/Direction arrows', label='Arrows'), R('/Arrow spacing'),
                          S('Pulse animation'), R('Pulse:/Pulse'), R('Pulse:/Speed'),
                          R('Pulse:/Width', label='Pulse width')]
    if kind == 'mesh':
        specs['Display'] = displaySpec('mesh')
        specs['Quality'] = [S('Quality'), R('/Colour cells by'), R('/Only bad cells'), R('/Limits'),
                            R('/Fields', label='Quality fields'),
                            N('Generate fields first if the metric list is empty.',
                              name='results.graphicEditor.mqHint'),
                            S('Colour map'),
                            R('Colour map/Log scale'), R('Colour map/Reverse'), R('Colour map/Control points'),
                            R('Colour map/'), R('Colour map/#2'), R('Colour map/Levels'),
                            R('Colour map/Banded', label='Discrete bands'),
                            S('Range'),
                            R('Range options/Lock'), R('Range options/Clip to range'),
                            R('Range options/Below range'), R('Range options/Above range'),
                            R('Range options/Link range with'),
                            S('Legend'),
                            R('Legend/Orientation'), R('Legend/Font'), R('Legend box/Range labels'),
                            R('Range options/Shared legend'), R('Legend box/Background'),
                            R('Legend box/Border')]
        specs['Filters'] = filtersSpec('mesh')
    return specs


def _byOrig(placed, tab, section, text):
    return _findOrig(placed, tab, section, text)


def _rules(editor, kind: str, placed: dict) -> None:
    """The decisions' hidden-until-enabled rules, widget transforms and captions."""
    fp = editor._panels.get('filters')
    pp = editor._panels.get('pathlines')

    def add(row, fn):
        if row is not None and fn is not None:
            row.conds.append(fn)

    # ---- Data / Seeds: the surfaces list, the time captions ------------------
    if kind in ('contour', 'vectors'):
        hint = 'Select at least one surface' if kind == 'contour' else 'No surfaces selected — click Select…'
        stackVertically(_byOrig(placed, 'Data', '', 'On surfaces'), hint=hint)
        timeCaptions(_byOrig(placed, 'Data', '', 'Time'))
    if kind == 'pathlines':
        stackVertically(_byOrig(placed, 'Seeds', '', 'Release from'),
                        hint='No surfaces selected — click Select…')
        seed = pp._seedType.currentData if pp is not None else (lambda: '')
        total = _byOrig(placed, 'Seeds', '', 'Total')
        if total is not None:
            total.conds = [lambda: seed() == 'planeGrid']
        # View aids: Show seeds + Drag handles on one row at the end of Seeds
        show = _byOrig(placed, 'Seeds', '', 'Show seeds')
        drag = _byOrig(placed, 'Seeds', '', 'Drag handles')
        if show is not None:
            rows = placed['Seeds']
            for r in (show, drag):
                if r is not None and r in rows:
                    rows.remove(r)
            dragConds = list(drag.conds) if drag is not None else []
            host = oneRow([show, drag], 'results.graphicEditor.viewAids')
            if host is not None:
                show.field = host
                if show.label is not None:
                    show.label.setText(editor.tr('View aids'))
                show.text = 'View aids'
                show.conds = []
                rows.append(show)
                if drag is not None and drag.label is not None:
                    drag.label.setParent(None)
                    drag.label.deleteLater()
                    dragField = drag.field
                    editor._gw6SubVisible = getattr(editor, '_gw6SubVisible', [])
                    editor._gw6SubVisible.append((dragField, lambda c=dragConds: all(_safe(x) for x in c)))

    # ---- Levels (contour) -------------------------------------------------------
    if kind == 'contour' and fp is not None:
        lines = lambda: (fp._contourMode.currentData() or '') in ('lines', 'both')   # noqa: E731
        lab = _byOrig(placed, 'Filters', 'Contour lines', 'Labels')
        if lab is not None:
            lab.conds = [lines]
            lab.indent = False

    # ---- Colour tab ---------------------------------------------------------------
    if kind in ('contour', 'vectors', 'pathlines'):
        modeRow = _byOrig(placed, 'Display', 'Appearance', 'Colour mode')
        solid = (lambda: modeRow.field.currentData() == 'solid') if modeRow is not None else (lambda: False)
        fixedTest = lambda: False   # noqa: E731
        if kind == 'vectors':
            cb = _byOrig(placed, 'Colour', 'Colour by', 'Colour by')
            fixedTest = (lambda: cb.field.currentData() == 'fixed') if cb is not None else fixedTest
            swatch = _byOrig(placed, 'Colour', 'Colour by', 'Colour')
            if swatch is not None:
                swatch.conds = [lambda: fixedTest() or solid()]
        if kind == 'pathlines':
            captions(_byOrig(placed, 'Colour', 'Colour by', 'Field'), ('field', 'component'))
        below = False
        for r in placed.get('Colour', []):
            if r.isSection and r.text == 'Colour map':
                below = True
            if below and not r.isSection:
                r.conds.append(lambda: not solid() and not fixedTest())
            if below and r.isSection:
                r.opts = dict(getattr(r, 'opts', {}), gate=lambda: not solid() and not fixedTest())
        showRow = _byOrig(placed, 'Colour', 'Legend', 'Show')
        if showRow is not None:
            shown = showRow.field.isChecked
            for key in LEGEND_DETAIL:
                sec, text = key.split('/', 1)
                add(_byOrig(placed, 'Colour', sec, text), shown)
            c = editor._panels.get('colour')
            place = _byOrig(placed, 'Colour', 'Legend', 'Place · x, y')
            if place is not None and c is not None:
                add(place, lambda: not c._autoPosition.isChecked())
        # Min · max of the range: editable only for a Custom range
        rng = _byOrig(placed, 'Colour', 'Map and range', 'Range')
        c = editor._panels.get('colour')
        if rng is not None and c is not None:
            edits = (c._ui.customRangeMin, c._ui.customRangeMax)

            def readOnly(*_a, box=rng.field, e=edits):
                custom = box.currentData() == 'custom'
                for w in e:
                    try:
                        w.setReadOnly(not custom)
                    except RuntimeError:
                        pass
            rng.field.currentIndexChanged.connect(readOnly)
            readOnly()

    # ---- Display tab ----------------------------------------------------------------
    if fp is not None and 'Display' in placed:
        pairs = (('Feature edges', 'Feature edges', ('Feature angle', 'Edge colour · width'), fp._featureEdges),
                 ('Curvature and normals', 'Normals', ('Normal length · max',), fp._normalGlyphs),
                 ('Surface LIC', 'LIC', ('Vector field', 'Steps · step size', 'Enhance contrast',
                                         'Enhanced LIC', 'LIC intensity'), fp._licOn))
        for section, _switch, rows, box in pairs:
            for text in rows:
                add(_byOrig(placed, 'Display', section, text), box.isChecked)
        grid2x2(_byOrig(placed, 'Display', 'Viewports', 'Shown in'))
        if kind == 'vectors':
            captionAfter(_byOrig(placed, 'Display', 'Detail', 'Max sampling points'),
                         'same as Sampling ▸ Max vectors')
    vol = _byOrig(placed, 'Display', 'Volume rendering', 'Volume')
    if vol is not None and isinstance(vol.field, QAbstractButton):
        for text in ('Field', 'Resolution', 'Opacity preset', 'Opacity function', 'Shading'):
            add(_byOrig(placed, 'Display', 'Volume rendering', text), vol.field.isChecked)

    # ---- Glyphs (vectors) --------------------------------------------------------------
    if kind == 'vectors':
        gu = editor._ui('graphic')
        notFixed = (lambda: not gu.vectorFixedLength.isChecked()) if gu is not None else (lambda: True)
        clamp = _byOrig(placed, 'Colour', 'Colour by', 'Clamp')
        mm = _byOrig(placed, 'Colour', 'Colour by', 'Min · max')
        if clamp is not None:
            clamp.conds = [notFixed]      # the clamp limits glyph length: off with Fixed length
        if mm is not None and clamp is not None:
            mm.conds = [lambda: notFixed() and clamp.field.isChecked()]
        captions(_byOrig(placed, 'Glyphs', '', 'Tip · shaft'), ('tip length', 'shaft radius'))

    # ---- Integration / Style (pathlines) ---------------------------------------------
    if kind == 'pathlines':
        captionAfter(_byOrig(placed, 'Integration', '', 'Terminal speed'), 'in the traced field’s units')
        style = pp._style.currentData if pp is not None else (lambda: '')
        field = _byOrig(placed, 'Style', '', 'Tube radius')
        if field is not None:
            rows = placed['Style']
            note = Row('Style', '', '', None, QLabel(editor.tr('Tube radius follows Integration ▸ Length units.')))
            note.field.setObjectName('results.graphicEditor.tubeRadiusNote')
            note.field.setWordWrap(True)
            note.field.setProperty('role', 'caption')
            note.conds = [lambda: style() == 'tube']
            rows.insert(rows.index(field) + 1, note)

    # ---- Quality (mesh) -------------------------------------------------------------
    if kind == 'mesh':
        from .graphic_editor import _scalarColourGate
        gate, _changed = _scalarColourGate(editor)
        for key in ('Orientation', 'Font'):
            add(_byOrig(placed, 'Quality', 'Legend', key), gate)
        limits = _byOrig(placed, 'Quality', '', 'Limits')
        if limits is not None and isinstance(limits.field, QLabel):
            from foamflow.view.main_window.menu.mesh import check_mesh_parser as cmp
            limits.field.setText(editor.tr(
                'Limits: non-orthogonality {:g}°, skewness {:g}, aspect ratio {:g}. '
                'Updates Filters ▸ Threshold on Save.').format(
                cmp.DEFAULT_NON_ORTH, cmp.DEFAULT_SKEW, cmp.DEFAULT_ASPECT))
            limits.indent = True
            if limits.label is not None:
                limits.label.setText('')


def _seedCollapsed(editor, placed: dict) -> None:
    """Give the closed-by-default sections their state once per session; a section
    that holds a non-default choice opens by itself."""
    from . import property_tools as pt
    c = editor._panels.get('colour')
    x = getattr(c, '_p4Extras', None) if c is not None else None
    fp = editor._panels.get('filters')

    def nonDefault(section: str) -> bool:
        try:
            if section == 'More map options' and x is not None:
                return x.usePoints.isChecked()
            if section == 'Out-of-range colours' and c is not None:
                return c._useRangeColors.isChecked() or c._useAboveRangeColor.isChecked()
            if section == 'Advanced' and fp is not None:
                return bool(fp._contourMode.currentData())
        except Exception:
            return False
        return False
    for title, rows in placed.items():
        for r in rows:
            if r.isSection and r.text in COLLAPSED_BY_DEFAULT and (title, r.text) not in _SEEDED:
                _SEEDED.add((title, r.text))
                if not nonDefault(r.text):
                    pt._COLLAPSED.add((title, r.text))
                else:
                    pt._COLLAPSED.discard((title, r.text))


# --------------------------------------------------------------------------- #
# the shared footer (decision 01): two rows of three for the 420 px column
def footerTwoRows(editor) -> None:
    outer = editor.layout()
    foot = None
    at = -1
    for i in range(outer.count()):
        lay = layoutAt(outer, i)
        if lay is not None and lay.indexOf(editor._advancedButton) >= 0:
            foot, at = lay, i
            break
    if foot is None:
        return
    tools = getattr(editor, '_propertyTools', None)
    copy = getattr(editor, '_copySettingsButton', None)
    first = [editor._advancedButton, copy, getattr(tools, 'resetButton', None)]
    second = [getattr(tools, 'undoButton', None), editor._cancelButton, editor._saveButton]
    while foot.count():
        foot.takeAt(0)
    outer.takeAt(at)
    box = QVBoxLayout()
    box.setObjectName('results.graphicEditor.footer')
    box.setSpacing(4)
    for widgets in (first, second):
        row = QHBoxLayout()
        for w in widgets:
            if w is not None:
                row.addWidget(w, 1)
        box.addLayout(row)
    outer.insertLayout(at, box)
    foot.setParent(None)
    foot.deleteLater()
    editor._saveButton.setProperty('primary', True)
    editor._saveButton.setDefault(True)


# --------------------------------------------------------------------------- #
def install(cls) -> None:
    """Wrap the editor: footer at construction, the regroup after each build."""
    init = cls.__init__

    def __init__(self, *args, **kwargs):
        init(self, *args, **kwargs)
        footerTwoRows(self)
    __init__.__name__ = '__init__'
    __init__.__wrapped__ = init
    from functools import update_wrapper; update_wrapper(__init__, init)   # keep annotations (FF-0770)
    cls.__init__ = __init__

    build = cls._build

    def _build(self) -> None:
        self._gw6SubVisible = []
        build(self)
        if self._graphic is None:
            return
        try:
            regroupEditor(self)
        except Exception:
            logger.exception('graphic editor: the regroup failed; the tabs keep their built order')
            return
        tools = getattr(self, '_propertyTools', None)
        if tools is not None:
            tools._decorated = set()
            tools._lastSignature = None
        self._refreshForms()
        self._dedupeObjectNames()
    _build.__name__ = '_build'
    _build.__wrapped__ = build
    from functools import update_wrapper; update_wrapper(_build, build)   # keep annotations (FF-0770)
    cls._build = _build

    refresh = cls._refreshForms

    def _refreshForms(self) -> None:
        refresh(self)
        for widget, fn in getattr(self, '_gw6SubVisible', []):
            try:
                widget.setVisible(fn())
            except RuntimeError:
                pass
    _refreshForms.__name__ = '_refreshForms'
    cls._refreshForms = _refreshForms

    from . import property_tools as pt
    pt.ADVANCED_SECTIONS = frozenset(pt.ADVANCED_SECTIONS | {'Culling'})
