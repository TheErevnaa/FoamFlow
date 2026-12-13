#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Glue of the cell selection editor into the Results workspace (feature CS).

Called from the ends of three modules, so no line of them moves (FF-H712):

* ``surface_editor_derived``: :func:`installNewMenu` adds the "+ New" section
  "Volumes" with "Cell selection (whole cells)" to ``DERIVED_NEW_MENU`` (read
  by the tree and the action bar), and :func:`wrapDerivedInstall` makes the
  surface editor's install also call :func:`installSurfaceEditor`, which shows
  :class:`CellSelectionEditor` inline for the ``cellSelection`` kind and for a
  saved derived surface whose operation is ``cellSelection``;
* ``results_tree``: :func:`installTree` puts saved selections in a
  "Cell selections" group under Surfaces;
* ``quick_graphic``: :func:`installQuickGraphic` adds the selection's Use
  actions to its context menu.

The operation itself (``derived_scaffold.OPERATIONS['cellSelection']``) is
registered by the persistence module of stream B.  Everything here works
whether or not it is registered yet: the "+ New" entry is added only once the
operation exists, and never twice.
"""
from __future__ import annotations

import logging
from types import SimpleNamespace
from uuid import UUID

logger = logging.getLogger(__name__)

OPERATION = 'cellSelection'
MENU_SECTION = 'Volumes'
MENU_LABEL = 'Cell selection (whole cells)'
TREE_GROUP = (OPERATION, 'Cell selections')      # group key = the kind, so "+" makes one


def isCellSelection(scaffold) -> bool:
    """True for a saved derived surface whose operation is ``cellSelection``."""
    return scaffold is not None and getattr(scaffold, 'operation', None) == OPERATION \
        and hasattr(scaffold, 'uuid')


def operationRegistered() -> bool:
    from foamflow.base.scaffold import derived_scaffold as ds
    return OPERATION in ds.OPERATIONS


def defaultApi():
    """The ``cell_selections`` sub-API of the Results API for the open case, or None."""
    try:
        from foamflow.services.results_api import results
        return getattr(results(), 'cell_selections', None)
    except Exception:
        logger.debug('cell selections: no Results API', exc_info=True)
        return None


#: what the inline editor is given; tests replace it with a stub factory
apiFactory = defaultApi


# --------------------------------------------------------------- "+ New"
def _hasEntry(menu) -> bool:
    return any(kind == OPERATION for _section, entries in (menu or ()) for _label, kind in entries)


def ensureNewMenuEntry(sed=None) -> bool:
    """Add ("Volumes", (("Cell selection (whole cells)", "cellSelection"),)) to
    ``surface_editor_derived.DERIVED_NEW_MENU`` once the operation is registered.
    True when it was added now."""
    if sed is None:
        from . import surface_editor_derived as sed
    if not operationRegistered() or _hasEntry(sed.DERIVED_NEW_MENU):
        return False
    sed.DERIVED_NEW_MENU = tuple(sed.DERIVED_NEW_MENU) + (newMenuSection(),)
    return True


def newMenuSection() -> tuple:
    """``derived_op.NEW_MENU_SECTION`` (the operation's own wording) when the
    operation module provides it, else ("Volumes", (("Cell selection (whole cells)",
    "cellSelection"),))."""
    try:
        from foamflow.base.selection import derived_op
        section = derived_op.NEW_MENU_SECTION
        if any(kind == OPERATION for _label, kind in section[1]):
            return (section[0], tuple(tuple(e) for e in section[1]))
    except (ImportError, AttributeError, IndexError, TypeError, ValueError):
        pass
    return (MENU_SECTION, ((MENU_LABEL, OPERATION),))


def installNewMenu(sed) -> None:
    ensureNewMenuEntry(sed)


def wrapDerivedInstall(sed) -> None:
    """Make ``sed.install(se)`` (called at the end of surface_editor) also install
    the inline cell selection editor."""
    if getattr(sed, '_cellSelectionWrapped', False):
        return
    sed._cellSelectionWrapped = True
    plain = sed.install

    def install(se):
        plain(se)
        installSurfaceEditor(se)

    sed.install = install


# --------------------------------------------------------------- inline editor
def _target(se, ref):
    """(scaffold or None, isNew) when ``ref`` is a cell selection; None otherwise."""
    if isinstance(ref, str) and ref == OPERATION:
        return None, True
    if isCellSelection(ref):
        return ref, False
    if isinstance(ref, (str, UUID)) and not (isinstance(ref, str) and ref in se._CLASSES):
        try:
            from foamflow.base.scaffold.scaffolds_db import ScaffoldsDB
            scaffold = ScaffoldsDB().findScaffold(ref)
        except Exception:
            return None
        if isCellSelection(scaffold):
            return scaffold, False
    return None


def _hideStandard(editor, keep):
    hidden = []
    from foamflow.view.widgets.layout_items import layoutEntries, layoutWidgets
    for widget, sub in layoutEntries(editor.layout()):
        widgets = [widget] if widget is not None else (layoutWidgets(sub) if sub is not None else [])
        for w in widgets:
            if w is not None and w is not keep and not w.isHidden():
                w.hide()
                hidden.append(w)
    editor._cellSelectionHidden = hidden


def _deactivate(editor):
    cse = getattr(editor, '_cellSelectionEditor', None)
    if cse is None or cse.isHidden():
        return
    cse.cancelPending()
    cse.hide()
    for w in getattr(editor, '_cellSelectionHidden', ()):
        w.show()
    editor._cellSelectionHidden = []


def _activate(se, editor, scaffold, isNew) -> bool:
    cse = getattr(editor, '_cellSelectionEditor', None)
    if cse is None:
        from .cell_selection_editor import CellSelectionEditor
        cse = CellSelectionEditor(api=apiFactory(), parent=editor)
        editor.layout().addWidget(cse)
        cse.saved.connect(lambda record, e=editor: _saved(e, record))
        cse.cancelled.connect(editor.cancel)
        cse.failed.connect(editor.failed)
        cse.showRequested.connect(lambda sid, e=editor: _showInGraphic(e, sid))
        editor._cellSelectionEditor = cse
    if cse.isHidden() or not getattr(editor, '_cellSelectionHidden', None):
        _hideStandard(editor, cse)
    cse.show()
    editor._kind, editor._scaffold, editor._isNew = OPERATION, scaffold, isNew
    editor._kindLabel.setText(editor.tr(se.KIND_LABELS.get(OPERATION, MENU_LABEL)))
    if isNew:
        cse.newSelection()
        return True
    if cse.api() is not None and cse.load(str(scaffold.uuid)):
        return True
    # no API (or it refused): show what is stored, read-only through the model
    try:
        from foamflow.base.selection.cell_selection import decode
        defn = decode(scaffold.params)
    except Exception as exc:
        cse._setError(str(exc))
        return True
    cse.load({'id': str(scaffold.uuid), 'name': scaffold.name, 'definition': defn, 'etag': None})
    return True


def _uuidOf(record):
    from .cell_selection_editor import _get, uuidText
    try:
        return UUID(uuidText(_get(record, 'id', '')))
    except (TypeError, ValueError):
        return None


def _saved(editor, record):
    """The selection was stored through the API: tell the workspace like a surface save."""
    from .cell_selection_editor import _get
    uid = _uuidOf(record)
    stored = None
    if uid is not None:
        try:
            from foamflow.base.scaffold.scaffolds_db import ScaffoldsDB
            stored = ScaffoldsDB().findScaffold(uid)
        except Exception:
            stored = None
    if stored is None:
        stored = SimpleNamespace(uuid=uid, name=str(_get(record, 'name', '')), operation=OPERATION)
    editor._scaffold, editor._isNew = stored, False
    editor.saved.emit(stored)
    editor.finished.emit(0)


def _showInGraphic(editor, selectionId):
    uid = _uuidOf({'id': selectionId})
    ws = editor._workspace()
    cse = editor._cellSelectionEditor
    if ws is None or uid is None:
        cse._useStatus.setText(cse.tr('Open the Results workspace to show it in a graphic.'))
        return None
    from . import quick_graphic
    return quick_graphic.queueOnSurface(ws, 'contour', uid)


def installSurfaceEditor(se) -> None:
    """Show the cell selection editor inline in ``se.SurfaceEditor`` for the
    ``cellSelection`` kind (``se`` = the surface_editor module)."""
    if getattr(se, '_cellSelectionInstalled', False):
        return
    se._cellSelectionInstalled = True
    se.KIND_LABELS.setdefault(OPERATION, MENU_LABEL)
    for name in ('_NO_WHILE_EDITING', '_NO_VALUES'):     # no drag handles, no sampling box
        value = tuple(getattr(se, name, ()))
        if OPERATION not in value:
            setattr(se, name, value + (OPERATION,))
    Editor = se.SurfaceEditor
    plainLoad, plainSave, plainValidate, plainDraft = (Editor.load, Editor.saveAsync,
                                                       Editor.validate, Editor._draft)

    def active(self):
        cse = getattr(self, '_cellSelectionEditor', None)
        return cse is not None and not cse.isHidden() and self._kind == OPERATION

    def load(self, ref):
        target = _target(se, ref)
        if target is None:
            _deactivate(self)
            return plainLoad(self, ref)
        return _activate(se, self, *target)

    async def saveAsync(self):
        if active(self):
            return await self._cellSelectionEditor.saveAsync()
        return await plainSave(self)

    def validate(self):
        if active(self):
            return self._cellSelectionEditor.validate()
        return plainValidate(self)

    def _draft(self):
        if not active(self):
            return plainDraft(self)
        from uuid import uuid4

        from foamflow.base.scaffold.derived_scaffold import DerivedScaffold
        from foamflow.base.selection.cell_selection import encode
        from .cell_selection_editor import CellSelectionFormError
        cse = self._cellSelectionEditor
        try:
            defn = cse.definition()
        except CellSelectionFormError as exc:
            raise se.FormError(str(exc)) from None
        uid = getattr(self._scaffold, 'uuid', None) or uuid4()
        return DerivedScaffold(uuid=uid, name=cse.name(), operation=OPERATION, sources='',
                               params=encode(defn))

    def cellSelectionEditor(self):
        return getattr(self, '_cellSelectionEditor', None)

    Editor.load = load
    Editor.saveAsync = saveAsync
    Editor.validate = validate
    Editor._draft = _draft
    Editor.cellSelectionEditor = cellSelectionEditor


# --------------------------------------------------------------- tree
def installTree(ResultsTree) -> None:
    """Saved selections go in a "Cell selections" group under Surfaces."""
    if getattr(ResultsTree, '_cellSelectionInstalled', False):
        return
    ResultsTree._cellSelectionInstalled = True
    plain = ResultsTree._surfaceGroupOf

    def _surfaceGroupOf(self, ref):
        if isCellSelection(getattr(ref, 'payload', None)):
            return TREE_GROUP
        return plain(self, ref)

    ResultsTree._surfaceGroupOf = _surfaceGroupOf
    try:
        ensureNewMenuEntry()
    except Exception:
        logger.debug('cell selections: "+ New" entry not added', exc_info=True)


# --------------------------------------------------------------- context menu
USE_ACTIONS = (('report', 'Report quantities'), ('plot', 'Plot over time'),
               ('exportCells', 'Export cells (VTU)…'), ('exportQuantities', 'Export quantities (CSV)…'))


def openAndRun(page, scaffold, key):
    """Open the selection in the inline editor and start one of its Use actions."""
    page._editScaffold(scaffold)
    editor = getattr(page, '_surfaceEditor', None)
    cse = getattr(editor, '_cellSelectionEditor', None) if editor is not None else None
    if cse is None or cse.selectionId() is None:
        return None
    return cse.runUse(key)


def installQuickGraphic(qg) -> None:
    """A selection's context menu also lists its Use actions."""
    if getattr(qg, '_cellSelectionInstalled', False):
        return
    qg._cellSelectionInstalled = True
    plain = qg.addSurfaceActions

    def addSurfaceActions(menu, page, scaffold):
        actions = plain(menu, page, scaffold)
        if not isCellSelection(scaffold):
            return actions
        header = menu.addSection(qg._tr(MENU_LABEL))
        header.setObjectName('results.surface.cellSelection.section')
        for key, label in USE_ACTIONS:
            action = menu.addAction(qg._tr(label))
            action.setObjectName('results.surface.cellSelection.' + key)
            action.triggered.connect(lambda _c=False, k=key, s=scaffold: openAndRun(page, s, k))
            actions.append(action)
        return actions

    qg.addSurfaceActions = addSurfaceActions
