# -*- coding: utf-8 -*-
"""GW.6 lane E (widget audit 2026-12-07, decisions results_ws/22..42, owner approved all):
the shared surface-editor frame and the per-kind labels of the inline surface editor.

Installed into ``surface_editor.SurfaceEditor`` by :func:`install`, called at the end of
surface_editor.py (after the derived kinds and the S6 command host), so no line of that
module moves (FF-H712).  Nothing here reads or writes a value: every widget, objectName,
operation and API path stays; a row that is hidden keeps its value, loads, saves and
round-trips as before.

Shared frame (every kind):
* 'While editing' is one row at the end of 'How it is defined': Live preview · Drag handles
  (the two check boxes keep their objectNames; the long captions become tooltips).
* 'Values on it' and 'Size and export' become one 'Values and export' box: Sample; Size +
  Compute; Export format + Export… with 'Every time (one file per time)' under them.  A kind
  with no values rows (point, region) keeps the title 'Size and export' and no Sample row.
* The five run-time rows (Output format, Write, Time steps between writes, Fields, Add as a
  function object) sit in a closed section 'Write during the run (function object) — <status>';
  it opens by itself when the surface has a function object.  'Time steps between writes' is
  hidden unless Write = Every N time steps (the enable rule that already drove it).
* 'Used by' is one line at the end, above Advanced… / Save / Cancel.
* The method / type / shape / placement combo gets a row label in the form; the +X +Y +Z /
  From the view shortcuts go on a second line under their vector field (420 px column).
"""
from __future__ import annotations

import logging

from PySide6.QtWidgets import (QCheckBox, QFormLayout, QHBoxLayout, QLabel, QListWidget, QSpinBox,
                               QToolButton, QVBoxLayout, QWidget)

from foamflow.view.results.disclosure import hideWhenDisabled; from foamflow.view.widgets.layout_items import widgetAt  # noqa: E702
from foamflow.view.widgets.collapsible_group import CollapsibleGroup

logger = logging.getLogger(__name__)

FO_TITLE = 'Write during the run (function object)'

# kind -> label of the method combo once it is a form row, and the key it goes in front of
# (None = first row).  Region keeps its clear label 'Cells from'.
METHOD_ROW = {
    'plane': ('Method', None),
    'line': ('Method', None),
    'point': ('Method', None),
    'region': ('Cells from', None),
    'curve': ('Type', None),
    'isoSurface': ('Method', 'val'),          # after Field, Component, Data range
    'slices': ('Placement', 'count'),        # after Origin, Normal
    'implicit': ('Shape', None),
}

# kind -> key -> (new label or None, new extra items) for the row specs (_FIELDS)
RELABEL = {
    'disk': {'ri': (None, {'caption': 'm'})},
    'line': {'linfo': ('Measured length', {})},
    'rake': {'N': ('Seed points', {}),
             'used': ('', {'text': 'Used for seeding pathlines (Streamlines ▸ Seeds ▸ From a rake)'})},
    'curve': {'pts': ('Control points', {}), 'also': ('', {}), 'N': ('Samples along it', {})},
    'isoClip': {'lo': (None, {'caption': ''})},
    'surfaceThreshold': {'src': ('Source surface', {}), 'lo': ('Keep where', {'caption': ''})},
    'surfaceSlice': {'src': ('Source surface', {}), 'step': (None, {'when': 'multiSlice'})},
    'wallOffset': {'walls': ('Wall patches', {}), 'dist': ('Distance', {})},
    'wallLayer': {'walls': ('Wall patches', {})},
    'streamline': {'src': ('Source surface', {})},
    'resample': {'bound': ('Extent', {})},
    'parallelogram': {'na': (None, {'caption': ''})},
}

# kind -> key -> (caption after the first box, caption after the second box)
PAIR_CAPTIONS = {
    'disk': {'nr': ('radial', 'around')},
    'parallelogram': {'na': ('to P1', 'to P2')},
    'isoClip': {'lo': ('min', 'max')},
    'surfaceThreshold': {'lo': ('min', 'max')},
}

# kind -> key -> caption added after a single field
SINGLE_CAPTIONS = {
    'wallLayer': {'layers': 'layers from the wall'},
    'resample': {'dims': 'nx ny nz'},
}

# kind -> key -> note row inserted directly under that key's row
NOTES = {
    'disk': {'ri': '0 = full disk'},
}

# kind -> key of a check list -> text shown while it is empty
EMPTY_HINTS = {
    'boundary': {'patches': 'No mesh loaded — open a case to select patches.'},
    'merge': {'srcs': 'No other surface yet.'},
    'wallOffset': {'walls': 'No mesh loaded — open a case to select wall patches.'},
    'wallLayer': {'walls': 'No mesh loaded — open a case to select wall patches.'},
}

# kind -> row order changes: key -> key it goes directly after
MOVE_AFTER = {
    'streamline': {'seeds': 'src'},
}


def _relabelSpecs(se):
    for kind, changes in RELABEL.items():
        rows = se._FIELDS.get(kind)
        if not rows:
            continue
        out = []
        for key, label, wkind, methods, needs, extra in rows:
            if key in changes:
                newLabel, newExtra = changes[key]
                if newLabel is not None:
                    label = newLabel
                extra = dict(extra, **newExtra)
            out.append((key, label, wkind, methods, needs, extra))
        se._FIELDS[kind] = tuple(out)
    for kind, moves in MOVE_AFTER.items():
        rows = list(se._FIELDS.get(kind, ()))
        for key, after in moves.items():
            row = next((r for r in rows if r[0] == key), None)
            if row is None:
                continue
            rows.remove(row)
            index = next(i for i, r in enumerate(rows) if r[0] == after)
            rows.insert(index + 1, row)
        se._FIELDS[kind] = tuple(rows)


def _formRow(form: QFormLayout, widget) -> int:
    index = form.indexOf(widget)
    return form.getItemPosition(index)[0] if index >= 0 else -1


def _replaceField(editor, key, container):
    """Put *container* in place of key's row widget in the form (same row, same label)."""
    form = editor._form
    row, methods, needs, when = editor._rows[key]
    r = _formRow(form, row)
    if r < 0:
        return
    label = form.itemAt(r, QFormLayout.ItemRole.LabelRole)
    text = label.widget().text() if label is not None and label.widget() is not None else ''
    taken = form.takeRow(r)
    if taken.labelItem is not None and taken.labelItem.widget() is not None:
        _dispose(taken.labelItem.widget())
    layout = QHBoxLayout(container)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.addWidget(row, 1)
    form.insertRow(r, text, container)
    editor._rows[key] = (container, methods, needs, when)
    return layout


def _dispose(widget):
    """Take a replaced label out now (hidden, unparented), then delete it."""
    widget.hide()
    widget.setParent(None)
    widget.deleteLater()


def _caption(text):
    caption = QLabel(text)
    caption.setProperty('role', 'caption')
    return caption


def _axesOnSecondLine(editor, key, prefix):
    """+X +Y +Z / From the view under the vector field; the field and Pick stay on line 1."""
    edit = editor._edits.get(key)
    row = editor._rows.get(key, (None,))[0]
    if edit is None or row is None or row.layout() is None:
        return
    from foamflow.view.widgets.xyz_boxes import rowWidget; edit, layout = rowWidget(edit), row.layout()  # noqa: E702
    names = {f'{prefix}{key}.{n}' for n in ('px', 'py', 'pz', 'view')}
    shortcuts, others = [], []
    while layout.count():
        item = layout.takeAt(0)
        w = item.widget()
        if w is None:
            continue
        (shortcuts if w.objectName() in names else others).append(w)
    if not shortcuts:
        for w in others:
            layout.addWidget(w, 1 if w is edit else 0)
        return
    host = QWidget(row)
    v = QVBoxLayout(host)
    v.setContentsMargins(0, 0, 0, 0)
    v.setSpacing(2)
    line1 = QHBoxLayout()
    for w in others:
        line1.addWidget(w, 1 if w is edit else 0)
    line2 = QHBoxLayout()
    for w in shortcuts:
        line2.addWidget(w)
    line2.addStretch(1)
    v.addLayout(line1)
    v.addLayout(line2)
    layout.addWidget(host, 1)


def _pairCaptions(editor, key, first, second):
    row = editor._rows.get(key, (None,))[0]
    if row is None or row.layout() is None:
        return
    layout = row.layout()
    # drop the one trailing caption, put one after each box
    for i in reversed(range(layout.count())):
        w = widgetAt(layout, i)
        if isinstance(w, QLabel) and w.property('role') == 'caption':
            layout.takeAt(i)
            _dispose(w)
    layout.insertWidget(1, _caption(editor.tr(first)))
    layout.addWidget(_caption(editor.tr(second)))


def _singleCaption(editor, key, text):
    row = editor._rows.get(key, (None,))[0]
    if row is None:
        return
    if isinstance(row, QSpinBox):
        row.setMaximumWidth(90)
    layout = _replaceField(editor, key, QWidget())
    if layout is not None:
        layout.addWidget(_caption(editor.tr(text)))
        layout.setStretch(0, 0)
        layout.addStretch(1)


def _noteUnder(editor, key, text):
    form = editor._form
    row = editor._rows.get(key, (None,))[0]
    r = _formRow(form, row) if row is not None else -1
    if r < 0:
        return
    note = _caption(editor.tr(text))
    note.setObjectName(f'{editor.objectName()}.{key}.note')
    note.setWordWrap(True)
    form.insertRow(r + 1, '', note)


def _emptyHint(editor, key, text):
    listing = editor._edits.get(key)
    if not isinstance(listing, QListWidget):
        return
    form = editor._form
    r = _formRow(form, editor._rows[key][0])
    hint = _caption(editor.tr(text))
    hint.setWordWrap(True)
    hint.setObjectName(listing.objectName() + '.empty')
    form.insertRow(r + 1, '', hint)
    form.setRowVisible(hint, listing.count() == 0)
    if listing.count() == 0:
        listing.setMaximumHeight(60)


def _methodRow(editor, label, beforeKey):
    combo = editor._method
    form = editor._form
    if combo is None or form is None:
        return
    if editor._bodyLayout.indexOf(combo) >= 0:
        editor._bodyLayout.removeWidget(combo)
    r = 0
    if beforeKey is not None and beforeKey in editor._rows:
        r = max(0, _formRow(form, editor._rows[beforeKey][0]))
    form.insertRow(r, editor.tr(label), combo)


def _planeOptions(editor):
    """Flip normal and Bounded by a box share one 'Options' row of two check boxes."""
    e = editor._edits
    if 'flip' not in e or 'bound' not in e:
        return
    form = editor._form
    flip, bound = e['flip'], e['bound']
    flip.setToolTip(flip.text())
    bound.setToolTip(bound.text())
    flip.setText(editor.tr('Flip normal'))
    bound.setText(editor.tr('Bounded by a box'))
    rb = _formRow(form, editor._rows['bound'][0])
    taken = form.takeRow(rb)
    if taken.labelItem is not None and taken.labelItem.widget() is not None:
        _dispose(taken.labelItem.widget())
    container = QWidget()
    rf = _formRow(form, editor._rows['flip'][0])
    taken = form.takeRow(rf)
    if taken.labelItem is not None and taken.labelItem.widget() is not None:
        _dispose(taken.labelItem.widget())
    layout = QHBoxLayout(container)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.addWidget(flip)
    layout.addWidget(bound)
    layout.addStretch(1)
    form.insertRow(rf, editor.tr('Options'), container)
    for key in ('flip', 'bound'):
        _row, methods, needs, when = editor._rows[key]
        editor._rows[key] = (container, methods, needs, when)


def _extraRows(editor):
    """Visibility rules of the decisions that the row specs cannot say."""
    kind, e, form = editor._kind, editor._edits, editor._form
    if form is None:
        return
    if kind == 'surfaceSlice' and 'step' in e and 'count' in e:
        shown = e['count'].value() > 1 and editor._rows['count'][0].isVisibleTo(editor._defined) \
            if False else e['count'].value() > 1
        form.setRowVisible(editor._rows['step'][0], shown)
    if kind == 'implicit' and 'c' in e:
        label = form.labelForField(editor._rows['c'][0])
        if label is not None:
            label.setText(editor.tr('Apex') if editor.method() == 'cone' else editor.tr('Centre'))
    for key, text in EMPTY_HINTS.get(kind, {}).items():
        listing = e.get(key)
        hint = editor.findChild(QLabel, (listing.objectName() + '.empty') if listing is not None else '')
        if hint is not None:
            form.setRowVisible(hint, listing.count() == 0)


def _frameInit(se, editor):
    PREFIX = se.PREFIX
    tr = editor.tr
    # ---- While editing: one row, moved into 'How it is defined' at each build
    box = editor._whileEditing
    old = box.layout()
    for w in (editor._live, editor._widget):
        label = old.labelForField(w)
        if label is not None:
            _dispose(label)
        old.removeWidget(w)
    QWidget().setLayout(old)          # drop the old form
    row = QHBoxLayout(box)
    row.setContentsMargins(0, 0, 0, 0)
    head = QLabel(tr('While editing:'))
    head.setObjectName(PREFIX + 'whileEditing.label')
    editor._live.setToolTip(editor._live.text())
    editor._widget.setToolTip(editor._widget.text())
    editor._live.setText(tr('Live preview'))
    editor._widget.setText(tr('Drag handles'))
    row.addWidget(head)
    row.addWidget(editor._live)
    row.addWidget(editor._widget)
    row.addStretch(1)
    box.setTitle('')
    box.setFlat(True)
    box.setStyleSheet('QGroupBox { border: none; margin-top: 0px; padding: 0px; }')

    # ---- Values and export: one box
    values = editor._values
    form = values.layout()
    keep = {}
    while form.rowCount():
        taken = form.takeRow(0)
        label = taken.labelItem.widget() if taken.labelItem is not None else None
        field = taken.fieldItem.widget() if taken.fieldItem is not None else None
        if label is not None:
            keep[field] = label.text()
            _dispose(label)
    size = getattr(editor, '_sizeExport', None)
    sizeRow = None
    oldHosts = []
    if size is not None:
        sform = size.layout()
        while sform.rowCount():
            taken = sform.takeRow(0)
            label = taken.labelItem.widget() if taken.labelItem is not None else None
            field = taken.fieldItem.widget() if taken.fieldItem is not None else None
            if label is not None:
                _dispose(label)
            if field is not None and field is not editor._exportStatus and sizeRow is None:
                sizeRow = field
            elif field is not None and field is not editor._exportStatus:
                oldHosts.append(field)   # the old export row host; its widgets move below
        size.setVisible(False)
    values.setTitle(tr('Values and export'))
    form.addRow(tr('Sample'), editor._interp)
    if sizeRow is not None:
        form.addRow(tr('Size'), sizeRow)
        export = QWidget()
        export.setObjectName(PREFIX + 'export.row')
        h = QHBoxLayout(export)
        h.setContentsMargins(0, 0, 0, 0)
        h.addWidget(editor._exportFormat, 1)
        h.addWidget(editor._exportButton)
        form.addRow(tr('Export'), export)
        form.addRow('', editor._exportAll)
        form.addRow('', editor._exportStatus)
    for host in oldHosts:
        _dispose(host)
    section = CollapsibleGroup(tr(FO_TITLE), PREFIX + 'foSection', values)
    body = QWidget()
    fo = QFormLayout(body)
    fo.setContentsMargins(0, 0, 0, 0)
    fo.addRow(tr('Output format'), editor._foFormat)
    # GW.7 r3: a region surface writes v13 volFieldValue over its cells; its operation has no
    # v13 default (volFieldValue.C:207 lookup), so the box starts on "Choose..." and the write
    # is refused until one is picked.
    from PySide6.QtWidgets import QComboBox
    from foamflow.openfoam.function_objects.point_region_sampling import VOL_OPERATIONS
    operation = getattr(editor, '_foOperation', None)
    if operation is None:
        operation = QComboBox()
        operation.setObjectName(PREFIX + 'foOperation')
        operation.addItem(tr('Choose...'), '')
        for op in VOL_OPERATIONS:
            operation.addItem(op, op)
        operation.currentIndexChanged.connect(editor._foOptionsChanged)
        editor._foOperation = operation
    fo.addRow(tr('Operation over the cells'), operation)
    editor._foForm = fo
    fo.addRow(tr('Write'), editor._foControl)
    fo.addRow(tr('Time steps between writes'), editor._foInterval)
    fo.addRow(tr('Fields'), editor._foFields)
    foRow = editor._foButton.parentWidget()
    fo.addRow('', foRow)
    section.setBodyWidget(body)
    form.addRow(section)
    editor._foSection = section
    hideWhenDisabled(editor._foInterval)

    # ---- Used by: one line at the end
    used = editor._usedByBox
    old = used.layout()
    old.removeWidget(editor._usedBy)
    old.removeWidget(editor._usedByDetail)
    QWidget().setLayout(old)
    line = QHBoxLayout(used)
    line.setContentsMargins(0, 0, 0, 0)
    head = QLabel(tr('Used by:'))
    head.setObjectName(PREFIX + 'usedBy.label')
    line.addWidget(head)
    line.addWidget(editor._usedBy)
    line.addWidget(editor._usedByDetail, 1)
    used.setTitle('')
    used.setFlat(True)
    used.setStyleSheet('QGroupBox { border: none; margin-top: 0px; padding: 0px; }')
    outer = editor.layout()
    outer.removeWidget(used)
    outer.insertWidget(outer.indexOf(editor._error), used)


def setFoTitle(editor, status: str):
    section = getattr(editor, '_foSection', None)
    if section is None:
        return
    title = editor.tr(FO_TITLE) + ' — ' + status
    section._title = title
    section._toggle.setText(title)
    section._elideTitle()


def install(se):
    """Install the frame and the per-kind layout into ``se.SurfaceEditor``."""
    if getattr(se, '_gw6FrameInstalled', False):
        return
    se._gw6FrameInstalled = True
    _relabelSpecs(se)
    Editor = se.SurfaceEditor
    PREFIX = se.PREFIX

    plainInit = Editor.__init__

    def __init__(self, *args, **kwargs):
        plainInit(self, *args, **kwargs)
        _frameInit(se, self)
        setFoTitle(self, self.tr('not set'))

    __init__.__wrapped__ = plainInit
    from functools import update_wrapper; update_wrapper(__init__, plainInit)   # keep annotations (FF-0770)
    Editor.__init__ = __init__

    plainClear = Editor._clearBody

    def _clearBody(self):
        if self._bodyLayout.indexOf(self._whileEditing) >= 0:
            self._bodyLayout.removeWidget(self._whileEditing)
            self._whileEditing.setParent(self)
        plainClear(self)

    Editor._clearBody = _clearBody

    plainBuild = Editor._build

    def _build(self, kind):
        plainBuild(self, kind)
        if self._form is None:
            return
        if kind in METHOD_ROW and self._method is not None:
            _methodRow(self, *METHOD_ROW[kind])
        for key, _label, _w, _m, _n, extra in se._FIELDS.get(kind, ()):
            if extra.get('axes'):
                _axesOnSecondLine(self, key, PREFIX)
        if kind == 'plane':
            _planeOptions(self)
        for key, (a, b) in PAIR_CAPTIONS.get(kind, {}).items():
            _pairCaptions(self, key, a, b)
        for key, text in SINGLE_CAPTIONS.get(kind, {}).items():
            _singleCaption(self, key, text)
        for key, text in NOTES.get(kind, {}).items():
            _noteUnder(self, key, text)
        for key, text in EMPTY_HINTS.get(kind, {}).items():
            _emptyHint(self, key, text)
        if kind == 'surfaceSlice' and 'count' in self._edits:
            self._edits['count'].valueChanged.connect(self._refreshRows)
        if kind == 'isoSurface' and 'drange' in self._edits and not self._edits['drange'].text():
            self._edits['drange'].setText(self.tr('not computed'))
        self._bodyLayout.addWidget(self._whileEditing)
        self._refreshRows()

    Editor._build = _build

    plainRows = Editor._refreshRows

    def _refreshRows(self, *args):
        plainRows(self, *args)
        _extraRows(self)

    Editor._refreshRows = _refreshRows

    plainWhen = Editor._when

    def _when(self, name):
        if name == 'multiSlice':          # Slice of a surface: Spacing only for more than one slice
            count = self._edits.get('count')
            return count is not None and count.value() > 1
        return plainWhen(self, name)

    Editor._when = _when

    plainChrome = Editor._refreshChrome

    def _refreshChrome(self):
        plainChrome(self)
        kind = self._kind
        if kind is None or kind == 'cellSelection':
            return
        noValues = kind in se._NO_VALUES
        self._values.setVisible(True)
        self._values.setTitle(self.tr('Size and export') if noValues else self.tr('Values and export'))
        form = self._values.layout()
        form.setRowVisible(self._interp, not noValues)
        # GW.7 r3: points (probes) and regions (volFieldValue) write a function object too
        form.setRowVisible(self._foSection, True)
        foForm = getattr(self, '_foForm', None)
        if foForm is not None:
            foForm.setRowVisible(self._foFormat, not noValues)      # probes / volFieldValue: no format
            foForm.setRowVisible(self._foOperation, kind == 'region')

    Editor._refreshChrome = _refreshChrome

    plainFo = Editor._refreshFoButton

    def _refreshFoButton(self):
        plainFo(self)
        entry = None
        if self._scaffold is not None and not self._isNew:
            try:
                entry = self.store().functionObject(self._scaffold.uuid)
            except Exception:
                logger.debug('surface editor: no function-object state', exc_info=True)
        if entry:
            setFoTitle(self, self.tr('set'))
        elif self._scaffold is not None and not self._foButton.isEnabled() and not self._isNew:
            setFoTitle(self, self.tr('not available'))
        else:
            setFoTitle(self, self.tr('not set'))
        opened = getattr(self, '_foOpenedFor', None)
        uid = getattr(self._scaffold, 'uuid', None)
        if opened != uid:
            # closed by default; opens by itself when this surface has a function object
            self._foSection.setCollapsed(not entry)
            self._foOpenedFor = uid
        elif entry:
            self._foSection.setCollapsed(False)

    Editor._refreshFoButton = _refreshFoButton
