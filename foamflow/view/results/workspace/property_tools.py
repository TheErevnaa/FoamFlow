#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""P4 VIEW-32 / VIEW-33 / VIEW-23: tools on the inline graphic editor.

``installPropertyTools(editor)`` adds, without rewriting the editor:

* VIEW-32  every section heading of every tab collapses and expands on a
           click (▾ / ▸), and a search box filters the rows of all tabs by
           their label, their section or their text; the first tab with a
           match is brought forward;
* VIEW-33  a "Show advanced" check box that reveals the rarely used rows
           (``ADVANCED_SECTIONS`` / ``ADVANCED_ROWS``) in place, next to the
           old "Advanced Settings..." dialog button;
* VIEW-23  "Undo" (back to the settings before the last Save, several levels)
           and "Reset display" (the display item's appearance and filter
           settings back to their defaults, itself undoable).

The row visibility the editor's own ``when=`` conditions compute is kept: a
row is shown only when its condition holds AND the search / collapse /
advanced state allows it.  Collapsed sections and the advanced choice are
remembered for the session.
"""
from __future__ import annotations

import asyncio
import copy
import logging

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QAbstractButton, QCheckBox, QFormLayout, QHBoxLayout,
                               QLabel, QLineEdit, QPushButton)

from foamflow.view.widgets.layout_items import childLayouts

logger = logging.getLogger(__name__)

SECTION_NAME = 'results.graphicEditor.section'

#: sections and rows hidden until "Show advanced" is ticked
ADVANCED_SECTIONS = frozenset({'Lighting', 'Detail'})
ADVANCED_ROWS = frozenset({'Cull', 'Presets', 'Number format', 'Width · height',
                           'Distribution', 'Processors', 'Max sampling points'})

#: session memory: (tab title, section title) collapsed; advanced shown
_COLLAPSED: set = set()
_STATE = {'advanced': False}

#: display-item properties a Reset puts back to their defaults
RESET_PREFIXES = ('clip.', 'thresh.', 'warp.', 'contour.', 'light.', 'edge.', 'lod.',
                  'color.processor', 'surface.smooth', 'display.', 'featureEdges.', 'curvature.', 'normals.', 'lic.')   # FF-0754
RESET_FIELDS = ('opacity', 'solidColor', 'color', 'edges', 'faces', 'frontFaceCulling')

_ARROW_OPEN, _ARROW_SHUT = '▾ ', '▸ '


# ---------------------------------------------------------------------- #
# row model of one EditorForm
def _sectionTitle(label: QLabel) -> str:
    text = label.text()
    for arrow in (_ARROW_OPEN, _ARROW_SHUT):
        if text.startswith(arrow):
            return text[len(arrow):]
    return text


def _rows(form):
    """[(index, sectionLabel|None, labelText, fieldWidget|None, isSection)]."""
    layout: QFormLayout = form._form
    out, section = [], None
    for i in range(layout.rowCount()):
        span = layout.itemAt(i, QFormLayout.ItemRole.SpanningRole)
        if span is not None and isinstance(span.widget(), QLabel) \
                and span.widget().objectName().startswith(SECTION_NAME):   # ~N deduped
            section = span.widget()
            out.append((i, section, _sectionTitle(section), section, True))
            continue
        label = layout.itemAt(i, QFormLayout.ItemRole.LabelRole)
        field = layout.itemAt(i, QFormLayout.ItemRole.FieldRole)
        if span is not None and field is None:
            field = span
        text = label.widget().text() if label is not None and isinstance(
            label.widget(), QLabel) else ''
        out.append((i, section, text, field.widget() if field is not None else None, False))
    return out


def _conditionHolds(form, widget) -> bool:
    for w, when in getattr(form, '_conditional', []):
        if w is widget:
            try:
                return bool(when())
            except Exception:
                return True
    return True


def _fieldText(widget) -> str:
    """Searchable text inside a row's field (check box / button captions)."""
    if widget is None:
        return ''
    parts = []
    for w in [widget] + widget.findChildren(QAbstractButton):
        if isinstance(w, QAbstractButton) and w.text():
            parts.append(w.text())
    return ' '.join(parts)


def isAdvanced(section: str, label: str) -> bool:
    return section in ADVANCED_SECTIONS or label in ADVANCED_ROWS


def applyFilter(form, tab: str, query: str, advanced: bool) -> int:
    """Set every row's visibility; returns the number of matching rows."""
    query = (query or '').strip().lower()
    rows = _rows(form)
    layout = form._form
    matches = 0
    # pass 1: plain rows
    shownIn: dict = {}
    sectionHit = {}
    for i, sec, text, widget, isSection in rows:
        if isSection:
            title = text
            sectionHit[sec] = bool(query) and query in title.lower()
            arrow = _ARROW_SHUT if (tab, title) in _COLLAPSED else _ARROW_OPEN
            if not sec.text().startswith(arrow):
                sec.setText(arrow + title)
            continue
        secTitle = _sectionTitle(sec) if sec is not None else ''
        ok = _conditionHolds(form, widget)
        if ok and not advanced and isAdvanced(secTitle, text):
            ok = False
        if ok and query:
            hit = (query in text.lower() or query in _fieldText(widget).lower()
                   or sectionHit.get(sec, False))
            ok = hit
            matches += int(hit)
        elif ok and sec is not None and (tab, secTitle) in _COLLAPSED:
            ok = False
        if ok:
            shownIn[sec] = shownIn.get(sec, 0) + 1
        layout.setRowVisible(i, ok)
    # pass 2: section headings
    for i, sec, title, widget, isSection in rows:
        if not isSection:
            continue
        ok = _conditionHolds(form, widget)
        if ok and not advanced and title in ADVANCED_SECTIONS:
            ok = False
        if ok and query:
            ok = shownIn.get(sec, 0) > 0
        layout.setRowVisible(i, ok)
    return matches


# ---------------------------------------------------------------------- #
# the editor
class _SectionClicks(QObject):
    def __init__(self, tools):
        super().__init__(tools.editor)
        self._tools = tools

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.MouseButtonRelease and isinstance(obj, QLabel):
            self._tools.toggleSection(obj)
            return True
        return False


class PropertyTools:
    def __init__(self, editor):
        self.editor = editor
        self._undo: list = []
        self._base = None             # the settings as last loaded / saved
        self._clicks = _SectionClicks(self)
        self._decorated: set = set()

        # search + advanced, above the tabs
        bar = QHBoxLayout()
        self.search = QLineEdit(editor)
        self.search.setObjectName('results.graphicEditor.search')
        self.search.setPlaceholderText(editor.tr('Search properties…'))
        self.search.textChanged.connect(lambda _t: self.apply(jump=True))
        bar.addWidget(self.search, 1)
        self.advanced = QCheckBox(editor.tr('Show advanced'), editor)
        self.advanced.setObjectName('results.graphicEditor.showAdvanced')
        self.advanced.setToolTip(editor.tr('Show the rarely used settings in place'))
        self.advanced.setChecked(_STATE['advanced'])
        self.advanced.toggled.connect(self._advancedToggled)
        bar.addWidget(self.advanced)
        outer = editor.layout()
        outer.insertLayout(1, bar)

        # undo + reset, in the footer after "Advanced Settings..."
        self.undoButton = QPushButton(editor.tr('Undo'), editor)
        self.undoButton.setObjectName('results.graphicEditor.undo')
        self.undoButton.setToolTip(editor.tr('Go back to the settings before the last Save'))
        self.undoButton.clicked.connect(lambda: self.undo())
        self.resetButton = QPushButton(editor.tr('Reset display'), editor)
        self.resetButton.setObjectName('results.graphicEditor.reset')
        self.resetButton.setToolTip(editor.tr(
            'Put the appearance and filter settings of this surface back to their '
            'defaults (Undo brings them back)'))
        self.resetButton.clicked.connect(lambda: self.resetDisplay())
        foot = None
        for lay in childLayouts(outer):
            if lay is not None and lay.indexOf(editor._advancedButton) >= 0:
                foot = lay
                break
        if foot is None:
            foot = QHBoxLayout()
            outer.addLayout(foot)
        at = foot.indexOf(editor._advancedButton)
        foot.insertWidget(at + 1, self.undoButton)
        foot.insertWidget(at + 2, self.resetButton)
        self._syncButtons()

        # wrap the editor's own refresh / save / load (instance attributes)
        original = editor._refreshForms

        def refreshForms():
            # R6-GFX-08: a keystroke in a text box changes no row condition; the
            # visibility pass over every row of every form (refresh + filter)
            # runs only when a condition, the search or the Advanced box did.
            signature = self._filterSignature()
            if signature is not None and signature == self._lastSignature:
                for form in self.forms().values():
                    form.refreshTexts()
                return
            original()
            self.apply()
            self._lastSignature = signature
        editor._refreshForms = refreshForms
        editor.saved.connect(self._onSaved)
        loadOriginal = editor.load

        def load(ref, *args, **kwargs):
            previous = editor._graphic
            self._lastSignature = None
            loadOriginal(ref, *args, **kwargs)
            if editor._graphic is not previous:
                self._undo = []
                self._base = snapshot(editor._graphic) if editor._graphic is not None else None
            self._syncButtons()
        editor.load = load

    # -- filtering --------------------------------------------------------- #
    def forms(self):
        return dict(self.editor._forms)

    _lastSignature = None

    def _filterSignature(self):
        try:
            conditions = tuple(
                (id(form), id(w), bool(when()))
                for form in self.forms().values()
                for w, when in getattr(form, '_conditional', []))
            return (conditions, self.search.text(), self.advanced.isChecked(),
                    tuple(sorted(_COLLAPSED)))
        except Exception:
            return None

    def _decorate(self, form) -> None:
        if id(form) in self._decorated:
            return
        self._decorated.add(id(form))
        for _i, sec, _t, _w, isSection in _rows(form):
            if isSection:
                sec.setCursor(Qt.CursorShape.PointingHandCursor)
                sec.setToolTip(self.editor.tr('Click to collapse or expand'))
                sec.installEventFilter(self._clicks)

    def _tabOf(self, form) -> str:
        for title, f in self.editor._forms.items():
            if f is form:
                return title
        return ''

    def apply(self, jump: bool = False) -> dict:
        query = self.search.text()
        counts = {}
        for title, form in self.forms().items():
            self._decorate(form)
            counts[title] = applyFilter(form, title, query, self.advanced.isChecked())
        if jump and query.strip():
            tabs = self.editor._tabs
            current = tabs.tabText(tabs.currentIndex()) if tabs.count() else ''
            if not counts.get(current):
                for i in range(tabs.count()):
                    if counts.get(tabs.tabText(i)):
                        tabs.setCurrentIndex(i)
                        break
        return counts

    def toggleSection(self, label: QLabel) -> None:
        for title, form in self.forms().items():
            for _i, sec, text, _w, isSection in _rows(form):
                if isSection and sec is label:
                    key = (title, text)
                    if key in _COLLAPSED:
                        _COLLAPSED.discard(key)
                    else:
                        _COLLAPSED.add(key)
                    self.apply()
                    return

    def isCollapsed(self, tab: str, section: str) -> bool:
        return (tab, section) in _COLLAPSED

    def _advancedToggled(self, on: bool) -> None:
        _STATE['advanced'] = bool(on)
        self.apply()

    # -- undo / reset ------------------------------------------------------ #
    def _syncButtons(self) -> None:
        self.undoButton.setEnabled(bool(self._undo))
        self.resetButton.setEnabled(getattr(self.editor, '_item', None) is not None)

    def _onSaved(self, *_args) -> None:
        # some rows write the model as they are edited, so the state to go back
        # to is the one held since the last load / save, not one taken at Save
        graphic = self.editor._graphic
        if self._base is not None:
            self._undo.append(self._base)
        self._base = snapshot(graphic) if graphic is not None else None
        self._syncButtons()

    def undoDepth(self) -> int:
        return len(self._undo)

    def undo(self):
        """Restore the settings before the last Save; returns the task."""
        editor = self.editor
        if not self._undo or editor._graphic is None:
            return None
        state = self._undo.pop()
        restore(editor._graphic, state)
        self._base = state
        return self._commit()

    def resetDisplay(self):
        """Defaults for the display item's appearance and filters (undoable)."""
        editor = self.editor
        item = getattr(editor, '_item', None)
        if editor._graphic is None or item is None:
            return None
        self._undo.append(snapshot(editor._graphic))
        resetItem(item)
        self._base = snapshot(editor._graphic)
        return self._commit()

    def _commit(self):
        editor = self.editor
        graphic = editor._graphic
        index = editor._itemCombo.currentIndex()
        times = list(editor._times)

        async def run():
            for item in list(getattr(graphic, 'displayItems', {}).values()):
                await item.markUpdated()
            await graphic.notifyReportUpdated()

        task, coro = None, run()
        try:
            task = asyncio.ensure_future(coro)
        except RuntimeError:            # no event loop (tests): the model is restored only
            coro.close()
        # rebuild the tabs from the restored model
        editor.load(graphic, times, kind=editor._kind,
                    customKind=editor._customKind or None)
        if 0 <= index < editor._itemCombo.count():
            editor._itemCombo.setCurrentIndex(index)
        self._syncButtons()
        return task


# ---------------------------------------------------------------------- #
# snapshots
def _copyValue(value):
    if isinstance(value, QColor):
        return QColor(value)
    try:
        return copy.deepcopy(value)
    except Exception:
        return value


def _graphicFields():
    from foamflow.base.graphic import graphic as g
    return g._PERSISTED_GRAPHIC_FIELDS, g._PERSISTED_ITEM_FIELDS


def snapshot(graphic) -> dict:
    gFields, iFields = _graphicFields()
    state = {'graphic': {f: _copyValue(getattr(graphic, f)) for f in gFields
                         if hasattr(graphic, f)},
             'renderOptions': dict(getattr(graphic, 'renderOptions', {}) or {}),
             'items': {}}
    for item in (getattr(graphic, 'displayItems', {}) or {}).values():
        state['items'][getattr(item, 'scaffoldUuid', None)] = (
            {f: _copyValue(getattr(item, f)) for f in iFields if hasattr(item, f)},
            dict(getattr(item, 'properties', {}) or {}))
    return state


def restore(graphic, state: dict) -> None:
    for name, value in state['graphic'].items():
        setattr(graphic, name, _copyValue(value))
    options = getattr(graphic, 'renderOptions', None)
    if isinstance(options, dict):
        options.clear()
        options.update(state['renderOptions'])
    live = {getattr(i, 'scaffoldUuid', None): i
            for i in (getattr(graphic, 'displayItems', {}) or {}).values()}
    for uid, (fields, props) in state['items'].items():
        item = live.get(uid)       # by surface: a save may rebuild the item objects
        if item is None:
            continue
        for name, value in fields.items():
            setattr(item, name, _copyValue(value))
        item.properties.clear()
        item.properties.update(props)


def resetItem(item) -> None:
    from foamflow.base.graphic.display_item import DisplayItem
    defaults = DisplayItem()
    for name in RESET_FIELDS:
        setattr(item, name, _copyValue(getattr(defaults, name)))
    for key in [k for k in item.properties if k.startswith(RESET_PREFIXES)]:
        del item.properties[key]


def installPropertyTools(editor) -> PropertyTools:
    editor._propertyTools = PropertyTools(editor)
    return editor._propertyTools


# ---------------------------------------------------------------------- #
# App API (S6-unlisted part 3): Search properties, Show advanced, a section
# heading's click, Reset display and Undo of the editor the Results page has
# open (``page._graphicEditor``) run the workspace family's operations
# (foamflow/commands/workspace/tree_ops: workspace.graphic_editor.*); the old
# bodies stay as ``...Local`` (another editor, or no page). Appended.

def _toolsPage(tools):
    """The page whose provider is attached and has these tools' editor open."""
    from foamflow.commands.shell import host
    page = getattr(host.attached('workspace'), '_page', None)
    if page is None or getattr(page, '_graphicEditor', None) is not tools.editor \
            or getattr(tools, '_commandDepth', 0):
        return None
    return page


class _ToolsOp:
    """An operation sets the tools' widgets: their slots keep their bodies."""

    def __init__(self, tools):
        self._tools = tools

    def __enter__(self):
        self._tools._commandDepth = getattr(self._tools, '_commandDepth', 0) + 1
        return self._tools

    def __exit__(self, *exc):
        self._tools._commandDepth -= 1
        return False


def _viaTools(tools, opId, params, local):
    page = _toolsPage(tools)
    if page is None:
        return local()
    from .results_workspace_page import _runWorkspace
    return _runWorkspace(page, opId, params)


def _searchChangedLocal(self, _text=None):
    return self.apply(jump=True)


def _searchChanged(self, text):
    return _viaTools(self, 'workspace.graphic_editor.search.set', {'text': text},
                     lambda: PropertyTools._searchChangedLocal(self, text))


def _advancedToggledCommand(self, on: bool) -> None:
    _viaTools(self, 'workspace.graphic_editor.advanced.set', {'on': bool(on)},
              lambda: PropertyTools._advancedToggledLocal(self, on))


def _toggleSectionCommand(self, label) -> None:
    key = None
    for title, form in self.forms().items():
        for _i, sec, text, _w, isSection in _rows(form):
            if isSection and sec is label:
                key = (title, text)
    if key is None or _toolsPage(self) is None:
        return PropertyTools.toggleSectionLocal(self, label)
    _viaTools(self, 'workspace.graphic_editor.section.set',
              {'tab': key[0], 'section': key[1], 'collapsed': key not in _COLLAPSED},
              lambda: PropertyTools.toggleSectionLocal(self, label))
    return None


def _undoCommand(self):
    if _toolsPage(self) is None or not self._undo or self.editor._graphic is None:
        return PropertyTools.undoLocal(self)
    _viaTools(self, 'workspace.graphic_editor.undo', {}, lambda: PropertyTools.undoLocal(self))
    return getattr(self, '_lastTask', None)


def _resetDisplayCommand(self):
    if _toolsPage(self) is None or self.editor._graphic is None or getattr(self.editor, '_item', None) is None:
        return PropertyTools.resetDisplayLocal(self)
    _viaTools(self, 'workspace.graphic_editor.reset', {}, lambda: PropertyTools.resetDisplayLocal(self))
    return getattr(self, '_lastTask', None)


_PropertyToolsInitNoCommands = PropertyTools.__init__


def _propertyToolsInitCommands(self, editor):
    _PropertyToolsInitNoCommands(self, editor)
    self.search.textChanged.disconnect()        # the one connection: apply(jump=True)
    self.search.textChanged.connect(lambda text: self._searchChanged(text))


PropertyTools._searchChangedLocal = _searchChangedLocal
for _name, _fn in (('_advancedToggled', _advancedToggledCommand), ('toggleSection', _toggleSectionCommand),
                   ('undo', _undoCommand), ('resetDisplay', _resetDisplayCommand)):
    setattr(PropertyTools, _name + 'Local', getattr(PropertyTools, _name))
    _fn.__name__ = _name
    _fn.__qualname__ = 'PropertyTools.' + _name
    _fn.__wrapped__ = getattr(PropertyTools, _name + 'Local')
    setattr(PropertyTools, _name, _fn)
_searchChanged.__qualname__ = 'PropertyTools._searchChanged'
_searchChanged.__wrapped__ = _searchChangedLocal
PropertyTools._searchChanged = _searchChanged
_propertyToolsInitCommands.__name__ = '__init__'
_propertyToolsInitCommands.__qualname__ = 'PropertyTools.__init__'
_propertyToolsInitCommands.__wrapped__ = _PropertyToolsInitNoCommands
PropertyTools.__init__ = _propertyToolsInitCommands
del _name, _fn


# provider methods (bound to the page's WorkspaceCommandHost)
def _hostTools(host):
    editor = getattr(host._page, '_graphicEditor', None)
    tools = getattr(editor, '_propertyTools', None)
    try:
        import shiboken6
        alive = tools is not None and shiboken6.isValid(editor)
    except Exception:  # noqa: BLE001
        alive = tools is not None
    if not alive:
        from foamflow.commands.errors import PreconditionFailed
        raise PreconditionFailed('no graphic editor is open (Edit graphic...)', reason='no_editor')
    return tools


def _rowsShown(tools) -> dict:
    out = {}
    for title, form in tools.forms().items():
        layout = form._form
        out[title] = sum(1 for i in range(layout.rowCount()) if layout.isRowVisible(i))
    return out


def hostEditorToolsState(host) -> dict:
    tools = _hostTools(host)
    editor = tools.editor
    tabs = editor._tabs
    graphic = editor._graphic
    return {'graphic': str(graphic.uuid) if graphic is not None else None,
            'search': tools.search.text(), 'advanced': tools.advanced.isChecked(),
            'collapsed': [{'tab': t, 'section': s} for t, s in sorted(_COLLAPSED)],
            'rows_shown': _rowsShown(tools), 'tab': tabs.tabText(tabs.currentIndex()) if tabs.count() else '',
            'undo': tools.undoDepth(), 'undo_enabled': tools.undoButton.isEnabled(),
            'reset_enabled': tools.resetButton.isEnabled()}


def hostEditorSearch(host, text) -> dict:
    tools = _hostTools(host)
    with _ToolsOp(tools):
        if tools.search.text() == text:
            counts = tools.apply(jump=True)
        else:
            tools.search.setText(text)          # textChanged: apply(jump=True), as typing does
            counts = tools.apply()
    return {'text': text, 'matches': counts}


def hostEditorAdvanced(host, on) -> dict:
    tools = _hostTools(host)
    with _ToolsOp(tools):
        if tools.advanced.isChecked() != bool(on):
            tools.advanced.setChecked(bool(on))     # toggled: _advancedToggled, as a click does
        else:                                       # the click already set the box (window path)
            PropertyTools._advancedToggledLocal(tools, bool(on))
    return {'on': tools.advanced.isChecked()}


def hostEditorSection(host, tab, section, collapsed) -> dict:
    tools = _hostTools(host)
    form = tools.forms().get(tab)
    label = next((sec for _i, sec, text, _w, isSection in (_rows(form) if form is not None else ())
                  if isSection and text == section), None)
    if label is None:
        from foamflow.commands.errors import NotFound
        raise NotFound(f'no section {section!r} in the tab {tab!r}', id=f'{tab}/{section}')
    if ((tab, section) in _COLLAPSED) != bool(collapsed):
        with _ToolsOp(tools):
            PropertyTools.toggleSectionLocal(tools, label)
    return {'tab': tab, 'section': section, 'collapsed': (tab, section) in _COLLAPSED}


def hostEditorReset(host) -> dict:
    tools = _hostTools(host)
    if tools.editor._graphic is None or getattr(tools.editor, '_item', None) is None:
        from foamflow.commands.errors import PreconditionFailed
        raise PreconditionFailed('the editor has no display item to reset', reason='no_item')
    with _ToolsOp(tools):
        tools._lastTask = PropertyTools.resetDisplayLocal(tools)
    return {'undo': tools.undoDepth()}


def hostEditorUndo(host) -> dict:
    tools = _hostTools(host)
    if not tools._undo or tools.editor._graphic is None:
        from foamflow.commands.errors import PreconditionFailed
        raise PreconditionFailed('there is nothing to undo', reason='nothing_to_undo')
    with _ToolsOp(tools):
        tools._lastTask = PropertyTools.undoLocal(tools)
    return {'undo': tools.undoDepth()}
