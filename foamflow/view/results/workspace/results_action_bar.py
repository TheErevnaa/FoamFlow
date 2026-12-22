#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""WP-20 / WP-J: the grouped Results action bar (mockup ``resultsHTML`` .rtb2,
``RMENU`` / ``RNEW``): ＋ New ▾, 📷 Capture ▾, 💾 Save ▾, then fit, refresh and
console.

This is an adapter over the existing controls (I-03).  Every entry holds NO
logic of its own: it looks the ORIGINAL widget up on the workspace page when it
fires and calls ``.click()`` (buttons) or ``.trigger()`` (the QActions of the
old drop-down menus), or calls the same ``GraphicView`` method the canvas's own
scene menu calls.  The old buttons stay constructed; the workspace page hides
their container outside Classic.

The Report and Plot drop-downs of the old bar list every type twice (open the
dialog, and "New ... Definition...").  Here each type is listed ONCE, and one
"New definition…" entry picks the type and triggers the old menu's matching
"New ... Definition..." action.
"""
from __future__ import annotations

import logging
from typing import Callable, Optional

from PySide6.QtCore import Qt
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (QInputDialog, QMenu, QToolButton,
                               QWidget)

from foamflow.view.widgets.narrow_widgets import WrapRowLayout, chevronInText

from .results_object import ResultsCategory
from .scaffold_actions import NEW_SURFACE_KINDS, SCAFFOLD_MENU, SURFACE_NEW_MENU, addTitledSection, orderedSections

logger = logging.getLogger(__name__)

# ---- RNEW.Surfaces (the Surfaces page) --------------------------------------
# (section, ((label, scaffold kind), ...)).  ONE source: WP-B's
# scaffold_actions.SURFACE_NEW_MENU (the tree's "+ New" menu reads it too).
# Region / Curve are the N-24 kinds (WP-40): offered here only, never in the
# Classic drop-down (R3).  Entries keep routing through the old Add-surface
# menu (I-03) so their enabled state mirrors it.
_SURFACE_SECTIONS = SURFACE_NEW_MENU
# ---- RMENU.new "Surfaces" (every other page) --------------------------------
_GENERIC_SURFACES = (('Plane', 'plane'), ('Iso-surface', 'isoSurface'),
                     ('Line', 'line'), ('Point', 'point'))

# A graphic entry's source:
#   ('button', attr)            -> workspace.<attr>.click()
#   ('menu', attr, text)        -> the action named <text> in workspace.<attr>.menu()
#   ('view', method)            -> currentView().<method>() (the canvas's own slot,
#                                  the one its scene menu calls), graphic required
#   ('sub', ((key, label, source), ...))  -> a submenu
_MORE_GRAPHICS = (
    ('vortex', 'Vortex cores (Q, λ2)', ('sub', (
        ('vortex.Q', 'Q-criterion iso-surface', ('view', '_createQIso')),
        ('vortex.lambda2', 'λ2 iso-surface', ('view', '_createLambda2Iso'))))),
    ('oilFlow', 'Oil-flow (wall) pathlines', ('view', '_openOilFlowDialog')),
    ('zones', 'Zone surfaces', ('view', '_openZonesPanel')),
    ('loadStreamLine', 'Load streamLine output', ('view', '_loadSetsVtk')),
    ('meshQuality', 'Mesh-quality fields', ('view', '_generateMeshQualityFields')),
    ('mesh', 'Mesh display', ('menu', '_newGraphicButton', 'Mesh Display')),
)
_CONTOUR = ('contour', 'Contour', ('button', '_contourButton'))
_VECTORS = ('vectors', 'Vectors', ('button', '_vectorsButton'))
_PATHLINES = ('pathlines', 'Streamlines', ('button', '_pathlinesButton'))
_PARTICLES = ('particleTracks', 'Particle tracks',
              ('menu', '_newGraphicButton', 'Particle tracks...'))
# ---- RNEW.Graphics (the Graphics page) --------------------------------------
_GRAPHIC_SECTIONS = (
    ('On surfaces', (_CONTOUR, _VECTORS)),
    ('Lines and particles', (
        _PATHLINES, (_PARTICLES[0], 'Particle tracks (DPM)', _PARTICLES[2]))),
    ('More graphics', _MORE_GRAPHICS),
)
# ---- RMENU.new "Graphics" (every other page) --------------------------------
_GENERIC_GRAPHICS = (_CONTOUR, _VECTORS, _PATHLINES, _PARTICLES,
                     ('more', 'More Graphics…', ('sub', _MORE_GRAPHICS)))

# ---- RMENU.cap / RMENU.save ---------------------------------------------------
_CAPTURE = (('Capture', (('Image', 'Image', '_imageButton'),
                         ('Record', 'Record', '_recordButton'),
                         ('Animation', 'Animation', '_animationButton'))),)
_SAVE = (('Save', (('Save Scene', 'Save Scene', '_saveSceneButton'),
                   ('Save Display State', 'Save Display State',
                    '_saveDisplayStateButton'))),
         ('Tools', (('Scene Tools...', 'Scene Tools…', '_sceneToolsButton'),)))
# ---- RMENU.anim (the Animations page's "＋ New animation ▾") -----------------
ANIMATION_TYPES = (('time', 'Time playback'), ('orbit', 'Orbit'),
                   ('camera', 'Camera path'), ('sweep', 'Section sweep'))   # FA-A53-3
# (key, glyph, tooltip, original button)
_ICONS = (
    ('fit', '⤢', 'Fit view', '_fitButton'),
    ('refresh', '⟳', 'Refresh', '_refreshButton'),
    ('console', '▭', 'Show Console / Mesh', '_applicationDocksButton'),
)
_DEFINITION_PREFIX = 'New '
_DEFINITION_SUFFIX = ' Definition...'


def _subMenu(menu: QMenu, title: str) -> QMenu:
    """A submenu PARENTED to ``menu``: PySide6 deletes the one
    ``QMenu.addMenu(title)`` returns once its Python wrapper is collected."""
    sub = QMenu(title, menu)
    menu.addMenu(sub)
    return sub


def _ellipsis(text: str) -> str:
    """The mockup's labels end in '…', the old menus' in '...'."""
    text = text.replace('&', '')
    return text[:-3] + '…' if text.endswith('...') else text


class ResultsActionBar(QWidget):
    """The grouped bar; owns menus only, never behaviour."""

    def __init__(self, workspace, parent=None):
        super().__init__(parent)
        self.setObjectName('results.actionBar')
        self._workspace = workspace
        self._category: Optional[ResultsCategory] = None
        self._entries: dict[str, QAction] = {}
        self._sourceOf: dict[str, Callable[[], object]] = {}

        # Wraps instead of widening: the floating sheet is fitted to the
        # page's minimum width, and a one-line bar alone set it at ~400 px.
        row = WrapRowLayout(self, spacing=2)
        row.setContentsMargins(0, 0, 0, 0)

        self._newButton = self._menuButton(
            'results.newButton', '＋ ' + self.tr('New') + ' ▾',
            self.tr('Add a surface, graphic, report or plot'), primary=True)
        self._captureButton = self._menuButton(
            'results.captureButton', '📷 ' + self.tr('Capture') + ' ▾',
            self.tr('Image, Record, Animation'))
        self._saveButton = self._menuButton(
            'results.saveButton', '💾 ' + self.tr('Save') + ' ▾',
            self.tr('Save Scene, Save Display State, Scene Tools'))
        for button in (self._newButton, self._captureButton, self._saveButton):
            row.addWidget(button)
        row.addStretch(1)

        self._iconButtons: dict[str, QToolButton] = {}
        for key, glyph, tip, attr in _ICONS:
            button = QToolButton(self)
            button.setObjectName(f'results.{key}Button')
            button.setText(glyph)
            button.setToolTip(self.tr(tip))
            button.setAutoRaise(True)
            button.setFixedSize(26, 26)          # the mockup's .ib icon button
            button.clicked.connect(lambda _=False, a=attr: self._fire(a))
            self._iconButtons[key] = button
            row.addWidget(button)

        self._animationMenu = None
        self.rebuild()

    # -- construction ------------------------------------------------------
    def _menuButton(self, name, text, tip, primary=False) -> QToolButton:
        button = QToolButton(self)
        button.setObjectName(name)
        button.setText(text)
        button.setToolTip(tip)
        button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        button.setMenu(QMenu(button))
        button.menu().aboutToShow.connect(self.syncEnabled)
        chevronInText(button)     # the text ends in '▾': no second, Qt-drawn arrow
        if primary:
            button.setProperty('primary', True)
        return button

    def setCategory(self, category) -> None:
        if category is not self._category:
            self._category = category
            self.rebuild()

    def category(self):
        return self._category

    def rebuild(self) -> None:
        self._entries.clear()
        self._sourceOf.clear()
        category = self._category

        menu = self._newButton.menu()
        menu.clear()
        for old in menu.findChildren(QMenu):   # clear() keeps parented submenus
            old.deleteLater()
        if category is ResultsCategory.SURFACES:
            for section, items in _SURFACE_SECTIONS:
                addTitledSection(menu, self.tr(section))
                self._addSurfaceEntries(menu, items)
        elif category is ResultsCategory.GRAPHICS:
            self._addGraphicsPageEntries(menu)
        else:
            addTitledSection(menu, self.tr('Surfaces'))
            self._addSurfaceEntries(menu, _GENERIC_SURFACES)
            addTitledSection(menu, self.tr('Graphics'))
            self._addGraphicEntries(menu, _GENERIC_GRAPHICS)
            addTitledSection(menu, self.tr('Data'))
            self._addDataMenu(_subMenu(menu, self.tr('Report…')), '_reportButton',
                              'new.data.report', self.tr('New Report Definition'))
            self._addDataMenu(_subMenu(menu, self.tr('Plot…')), '_plotButton',
                              'new.data.plot', self.tr('New Plot Definition'))

        for button, spec, prefix in ((self._captureButton, _CAPTURE, 'capture'),
                                     (self._saveButton, _SAVE, 'save')):
            menu = button.menu()
            menu.clear()
            for section, items in spec:
                addTitledSection(menu, self.tr(section))
                for key, label, attr in items:
                    self._addButtonEntry(menu, f'{prefix}.{key}', label, attr)

        if self._animationMenu is not None:
            self._fillAnimationMenu(self._animationMenu)

    def _addGraphicsPageEntries(self, menu) -> None:
        """RNEW.Graphics through WP-C's ``graphic_custom.populateNewGraphicMenu``
        (presets -> ``_queueNewGraphic``, More graphics -> the custom-kind
        editors), plus the old drop-down's "Custom..." so its slot stays
        reachable outside Classic.  Falls back to ``_GRAPHIC_SECTIONS``."""
        try:
            from .graphic_custom import populateNewGraphicMenu
            actions = populateNewGraphicMenu(menu, self._workspace)
        except Exception:
            logger.exception('Results action bar: graphic_custom menu unavailable')
            actions = None
        if actions is None:
            for section, items in _GRAPHIC_SECTIONS:
                addTitledSection(menu, self.tr(section))
                self._addGraphicEntries(menu, items)
        else:
            for action in actions:
                key = action.objectName()[len('results.'):]
                self._entries[key] = action
                self._sourceOf[key] = lambda a=action: a
        self._addEntry(menu, 'new.graphic.custom', _ellipsis(self.tr('Custom...')),
                       lambda: self._menuAction('_newGraphicButton', 'Custom...'))

    def _addSurfaceEntries(self, menu, items) -> None:
        for label, kind in items:
            self._addEntry(menu, f'new.surface.{kind}', label,
                           lambda k=kind: self._surfaceAction(k))

    def _addGraphicEntries(self, menu, items, keyPrefix='new.graphic') -> None:
        for key, label, source in items:
            fullKey = f'{keyPrefix}.{key}'
            kind = source[0]
            if kind == 'sub':
                sub = _subMenu(menu, self.tr(label))
                sub.setObjectName(f'results.{fullKey}')
                self._addGraphicEntries(sub, source[1], keyPrefix)
            elif kind == 'button':
                self._addButtonEntry(menu, fullKey, label, source[1])
            elif kind == 'menu':
                self._addEntry(menu, fullKey, label,
                               lambda a=source[1], t=source[2]: self._menuAction(a, t))
            elif kind == 'view':
                from .graphic_custom import VIEW_SLOT_DATA
                action = self._addEntry(menu, fullKey, label,
                                        lambda m=source[1]: self._viewCall(m))
                action.setData(VIEW_SLOT_DATA.get(source[1]))   # OLD-P3-D4: FA-A47-2 data gate

    def _addDataMenu(self, submenu, attr: str, keyPrefix: str, pickTitle: str) -> None:
        """Each old Report / Plot entry ONCE; one "New definition…" picks a type."""
        old = getattr(self._workspace, attr, None)
        oldMenu = old.menu() if old is not None else None
        if oldMenu is None:
            return
        definitions = []
        for action in oldMenu.actions():
            if action.isSeparator():
                continue
            text = action.text().replace('&', '')
            if text.startswith(_DEFINITION_PREFIX) and text.endswith(_DEFINITION_SUFFIX):
                definitions.append(text)
                continue
            self._addEntry(submenu, f'{keyPrefix}.{text}', _ellipsis(text),
                           lambda a=attr, t=text: self._menuAction(a, t))
        if definitions:
            submenu.addSeparator()
            self._addEntry(submenu, f'{keyPrefix}.newDefinition',
                           self.tr('New definition…'),
                           lambda a=attr, t=pickTitle: self._pickDefinition(a, t))
            # The picker reaches each "New <type> Definition..." for a user; the
            # same old actions also stay addressable by name (ROUTES.json, G8)
            # inside a submenu whose own entry is hidden (a hidden QAction is
            # also disabled in Qt), so the menu still lists each type once.
            byName = _subMenu(submenu, self.tr('New definition'))
            byName.setObjectName(f'results.{keyPrefix}.byName')
            byName.menuAction().setVisible(False)
            for text in definitions:
                self._addEntry(byName, f'{keyPrefix}.{text}', _ellipsis(text),
                               lambda a=attr, t=text: self._menuAction(a, t))

    def _addButtonEntry(self, menu, key, label, attr) -> None:
        self._addEntry(menu, key, label,
                       lambda a=attr: getattr(self._workspace, a, None))

    def _addEntry(self, menu, key, label, resolve) -> QAction:
        action = menu.addAction(self.tr(label))
        action.setObjectName(f'results.{key}')
        action.triggered.connect(lambda _=False, r=resolve: self._run(r))
        self._entries[key] = action
        self._sourceOf[key] = resolve
        return action

    # -- RMENU.anim ----------------------------------------------------------
    def animationMenu(self, parent=None) -> QMenu:
        """The mockup's "＋ New animation ▾" menu (Time playback, Orbit,
        Camera path) for the Animations page's button (WP-I attaches it)."""
        # Owned by the bar, not by ``parent``: a page's button can be deleted
        # with its page while the bar (and this menu) lives on.
        if self._animationMenu is None:
            self._animationMenu = QMenu(self)
            self._animationMenu.setObjectName('results.newAnimationMenu')
            self._animationMenu.aboutToShow.connect(self.syncEnabled)
        self._fillAnimationMenu(self._animationMenu)
        return self._animationMenu

    def _fillAnimationMenu(self, menu) -> None:
        menu.clear()
        menu.addSection(self.tr('New animation'))
        for kind, label in ANIMATION_TYPES:
            self._addEntry(menu, f'animation.{kind}', label,
                           lambda k=kind: self._animationAction(k))

    def _animationAction(self, kind: str):
        """The shown Animations page's ``newRecipe(kind)`` (a saved recipe);
        without that page, the workspace's own animation tool for ``kind``."""
        ws = self._workspace
        page = ws.shownPage() if hasattr(ws, 'shownPage') else None
        newRecipe = getattr(page, 'newRecipe', None)
        if kind == 'sweep':
            # FA-A53-3: a section sweep is a recipe of the Animations page that
            # sweeps the section tool's plane; offered while that tool is on
            ready = getattr(page, '_sectionSweepReady', None)
            if not callable(newRecipe) or not callable(ready) or not ready():
                return None
        if callable(newRecipe):
            return lambda: newRecipe(kind)
        tool = getattr(ws, '_openAnimationTool', None)
        return (lambda: tool(kind)) if callable(tool) else None

    # -- resolution (looked up at trigger time, never cached) ---------------
    def _surfaceAction(self, kind: str):
        button = getattr(self._workspace, '_addSurfaceButton', None)
        menu = button.menu() if button is not None else None
        if kind in {k for _label, k in NEW_SURFACE_KINDS}:
            return self._newKindAction(kind)
        kinds = [k for _label, k in SCAFFOLD_MENU]
        if menu is None or kind not in kinds:
            return None
        actions = menu.actions()
        index = kinds.index(kind)
        return actions[index] if index < len(actions) else None

    def _newKindAction(self, kind: str):
        """N-24 kinds have no entry in the old Add-surface menu: an action that
        calls the workspace's own ``_addSurface`` (looked up when it fires)."""
        cache = self.__dict__.setdefault('_newKindActions', {})
        action = cache.get(kind)
        if action is None:
            action = QAction(self)
            action.triggered.connect(
                lambda _=False, k=kind: self._workspace._addSurface(k))
            cache[kind] = action
        return action

    def _menuAction(self, attr: str, text: str):
        button = getattr(self._workspace, attr, None)
        menu = button.menu() if button is not None else None
        if menu is None:
            return None
        for action in menu.actions():
            if action.text().replace('&', '') == text.replace('&', ''):
                return action
        return None

    def _viewCall(self, method: str):
        """A call of the canvas's own slot; the workspace explains when no
        graphic is displayed (the slots need one)."""
        def call():
            ws = self._workspace
            view = ws._currentViewOrWarn(requireGraphic=True)
            if view is None or getattr(view, '_graphic', None) is None:
                return
            fn = getattr(view, method, None)
            if fn is None:
                logger.warning('Results action bar: the canvas has no %s', method)
                return
            fn()
        return call

    def _pickDefinition(self, attr: str, title: str):
        """Pick the type, then trigger the old menu's "New <type> Definition..."."""
        def pick():
            button = getattr(self._workspace, attr, None)
            menu = button.menu() if button is not None else None
            if menu is None:
                return
            byLabel = {}
            for action in menu.actions():
                text = action.text().replace('&', '')
                if text.startswith(_DEFINITION_PREFIX) and text.endswith(_DEFINITION_SUFFIX):
                    byLabel[text[len(_DEFINITION_PREFIX):-len(_DEFINITION_SUFFIX)]] = action
            if not byLabel:
                return
            label, ok = QInputDialog.getItem(
                self._workspace if isinstance(self._workspace, QWidget) else self,
                title, self.tr('Type:'), list(byLabel), 0, False)
            if ok and label in byLabel:
                byLabel[label].trigger()
        return pick

    def _fire(self, attr: str) -> None:
        button = getattr(self._workspace, attr, None)
        if button is not None and button.isEnabled():
            button.click()

    def _run(self, resolve) -> None:
        target = resolve()
        if target is None:
            logger.warning('Results action bar: original control is missing')
            return
        if isinstance(target, QAction):
            target.trigger()
        elif hasattr(target, 'click'):
            if target.isEnabled():
                target.click()
        elif callable(target):
            target()

    # -- state -------------------------------------------------------------
    def syncEnabled(self) -> None:
        """Mirror the enabled state of each original control onto its entry."""
        for key, action in self._entries.items():
            try:
                target = self._sourceOf[key]()
            except Exception:
                target = None
            enabled = target is not None and (
                target.isEnabled() if hasattr(target, 'isEnabled') else True)
            action.setEnabled(enabled)
        _nameRecordEntry(self)
        from .graphic_custom import syncNewGraphicEntries
        syncNewGraphicEntries(list(self._entries.values()))   # OLD-P3-D4: hide entries without data

    def entries(self) -> dict:
        return dict(self._entries)

    def entry(self, key: str) -> Optional[QAction]:
        return self._entries.get(key)

    def iconButton(self, key: str) -> QToolButton:
        return self._iconButtons[key]

# P4 surf: the derived kinds as a "Derived" section of the + New surface menu
# (the tree's grouped menu adds the same section).
from .surface_editor_derived import DERIVED_NEW_MENU as _P4_DERIVED_NEW_MENU  # noqa: E402

_SURFACE_SECTIONS = orderedSections(SURFACE_NEW_MENU, _P4_DERIVED_NEW_MENU)    # RG-112
_P4SurfSurfaceAction = ResultsActionBar._surfaceAction


def _p4SurfSurfaceAction(self, kind: str):
    from foamflow.base.scaffold.derived_scaffold import isDerivedKind
    if isDerivedKind(kind):
        return self._newKindAction(kind)      # calls the workspace's _addSurface(kind)
    return _P4SurfSurfaceAction(self, kind)


ResultsActionBar._surfaceAction = _p4SurfSurfaceAction


# ---------------------------------------------------------------------------
# App API (S6-unlisted part 3): an entry of the bar's menus and the fit /
# refresh / console buttons run ``workspace.action_bar.trigger``
# (foamflow/commands/workspace/tree_ops) when the bar is the page's whose
# provider is attached; "New definition…" asks the type here (the same
# picker), then runs the operation with it. The old bodies stay as
# ``_runLocal`` / ``_fireLocal`` (a bar without that page, or a call made
# while one of the page's operations runs). Appended, not moved (FF-H712).

ResultsActionBar._runLocal = ResultsActionBar._run
ResultsActionBar._fireLocal = ResultsActionBar._fire
_NEW_DEFINITION = '.newDefinition'


def _barPage(bar):
    from foamflow.commands.shell import host
    page = getattr(host.attached('workspace'), '_page', None)
    if page is None or getattr(page, '_actionBar', None) is not bar or getattr(page, '_windowOpDepth', 0):
        return None
    return page


def _definitionActions(bar, attr: str) -> dict:
    """{type label: the old menu's "New <type> Definition..." action}."""
    button = getattr(bar._workspace, attr, None)
    menu = button.menu() if button is not None else None
    byLabel = {}
    for action in (menu.actions() if menu is not None else ()):
        text = action.text().replace('&', '')
        if text.startswith(_DEFINITION_PREFIX) and text.endswith(_DEFINITION_SUFFIX):
            byLabel[text[len(_DEFINITION_PREFIX):-len(_DEFINITION_SUFFIX)]] = action
    return byLabel


def _definitionSource(key: str):
    """(old button attribute, picker title) of a "New definition…" entry."""
    return ('_reportButton', 'New Report Definition') if key.startswith('new.data.report') \
        else ('_plotButton', 'New Plot Definition')


def _runCommand(self, resolve) -> None:
    page = _barPage(self)
    key = next((k for k, r in self._sourceOf.items() if r is resolve), None) if page is not None else None
    if key is None:
        return ResultsActionBar._runLocal(self, resolve)
    from .results_workspace_page import _runWorkspace
    params = {'entry': key}
    if key.endswith(_NEW_DEFINITION):
        attr, title = _definitionSource(key)
        byLabel = _definitionActions(self, attr)
        if not byLabel:
            return None
        label, ok = QInputDialog.getItem(
            self._workspace if isinstance(self._workspace, QWidget) else self,
            self.tr(title), self.tr('Type:'), list(byLabel), 0, False)
        if not (ok and label in byLabel):
            return None
        params['type'] = label
    _runWorkspace(page, 'workspace.action_bar.trigger', params)
    return None


def _fireCommand(self, attr: str) -> None:
    page = _barPage(self)
    key = next((k for k, _g, _t, a in _ICONS if a == attr), None) if page is not None else None
    if key is None:
        return ResultsActionBar._fireLocal(self, attr)
    from .results_workspace_page import _runWorkspace
    _runWorkspace(page, 'workspace.action_bar.trigger', {'entry': key})
    return None


for _name, _fn in (('_run', _runCommand), ('_fire', _fireCommand)):
    _fn.__name__ = _name
    _fn.__qualname__ = 'ResultsActionBar.' + _name
    _fn.__wrapped__ = getattr(ResultsActionBar, _name + 'Local')
    setattr(ResultsActionBar, _name, _fn)
del _name, _fn


def _precondition(message, reason):
    from foamflow.commands.errors import PreconditionFailed
    return PreconditionFailed(message, reason=reason)


def hostActionBarState(host) -> dict:
    bar = host._page._actionBar
    bar.syncEnabled()
    category = bar.category()
    entries = [{'entry': k, 'label': a.text(), 'enabled': bool(a.isEnabled()), 'shown': bool(a.isVisible())}
               for k, a in sorted(bar.entries().items())]
    icons = [{'entry': k, 'tip': bar.iconButton(k).toolTip(),
              'enabled': bool(getattr(bar._workspace, a, None) is not None
                              and getattr(bar._workspace, a).isEnabled())} for k, _g, _t, a in _ICONS]
    return {'page': category.value if category is not None else None, 'entries': entries, 'icons': icons}


def hostActionBarTrigger(host, entry, type=None) -> dict:
    page = host._page
    bar = page._actionBar
    from .results_workspace_page import _WindowOp
    icon = next((a for k, _g, _t, a in _ICONS if k == entry), None)
    if icon is not None:
        button = getattr(bar._workspace, icon, None)
        if button is None or not button.isEnabled():
            raise _precondition(f'{entry} is not available now', 'disabled')
        with _WindowOp(page):
            ResultsActionBar._fireLocal(bar, icon)
        return {'entry': entry, 'ran': True}
    resolve = bar._sourceOf.get(entry)
    if resolve is None:
        from .results_workspace_page import _notFound
        raise _notFound('action-bar entry', entry)
    if entry.endswith(_NEW_DEFINITION):
        attr, _title = _definitionSource(entry)
        byLabel = _definitionActions(bar, attr)
        if not type:
            from foamflow.commands.shell import kit
            raise kit.bad('type', 'empty', f'the type of the new definition: one of {list(byLabel)}')
        if type not in byLabel:
            from foamflow.commands.shell import kit
            raise kit.bad('type', 'not_a_choice', f'one of {list(byLabel)}')
        with _WindowOp(page):
            byLabel[type].trigger()
        return {'entry': entry, 'type': type, 'ran': True}
    target = resolve()
    if target is None:
        raise _precondition(f'the control of {entry} is not there', 'missing')
    if hasattr(target, 'isEnabled') and not target.isEnabled():
        raise _precondition(f'{entry} is not available now', 'disabled')
    with _WindowOp(page):
        ResultsActionBar._runLocal(bar, resolve)
    return {'entry': entry, 'ran': True}


def _nameRecordEntry(bar) -> None:
    """RG-139: Capture > Record reads "Stop recording" while the view records."""
    from .results_workspace_page import _recordWord
    for key, action in bar._entries.items():
        if key.rsplit('.', 1)[-1] == 'Record':
            idle = action.property('idleText') or action.text()
            action.setProperty('idleText', idle)
            action.setText(_recordWord(bar._workspace, idle))
