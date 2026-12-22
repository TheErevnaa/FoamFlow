#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Results > Scenes page (WP-26, WP-G; plan N-27/N-28, decision D-3).

Three tabs, as the mockup's ``scenesHTML`` (Saved scenes / Scene tools / Screenshot):

* Saved scenes - ONE list. Saved scenes, older display states and the named
  views of the displayed graphic are all scenes; a named view holds only a
  camera. Chips say what each one saves; Apply really restores it.
* Scene tools - STSPEC inline: views and camera, lights, background,
  annotations, mirror / periodic repeats, viewports, camera animation, the
  time toolbar's settings and the publication preset, over the view's own
  slots and ``scene_tools`` (renderOptions, the scene renderers).
* Screenshot - SHOTSPEC: the ScreenshotDialog options, folder + numbered
  file, Save screenshot and Copy to clipboard.

``registerPages`` registers the page (WP-20); ``showTab`` opens a tab by name.
"""
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Callable, Optional

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPixmap
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFileDialog, QFormLayout, QFrame, QSlider,
    QGroupBox, QHBoxLayout, QLabel, QLineEdit, QPushButton,
    QScrollArea, QSpinBox, QTabWidget, QVBoxLayout, QWidget,
)

from foamflow.base.graphic.scene_model import (
    DisplayState, ResultsWorkspaceStateManager, Scene,
)
from foamflow.view.results.workspace.results_object import (
    ResultsCategory, ResultsObjectRef,
)

from foamflow.view.results.workspace.fit_helpers import fitResultsPage
from foamflow.view.results.workspace.path_field import ElidedPathEdit, pathBlock
from foamflow.view.widgets.narrow_widgets import wrapRow
from foamflow.view.results.not_saved import showNotSaved

logger = logging.getLogger(__name__)

TABS = ('saved', 'tools', 'shot')
TAB_TITLES = {'saved': 'Saved scenes', 'tools': 'Scene tools', 'shot': 'Screenshot'}

# (key, label) of the five View Settings kinds that the old category listed;
# they go to ResultsWorkspacePage._openViewSettingTool(kind) unchanged (E-09).
VIEW_SETTING_KINDS = (
    ('views', 'Views'),
    ('background', 'Background'),
    ('lights', 'Lights'),
    ('annotations', 'Annotations'),
    ('colormap', 'Colormap'),
)

STANDARD_VIEWS = ('+x', '-x', '+y', '-y', '+z', '-z', 'iso')


# ---------------------------------------------------------------------- #
# Loaders: keep old saved display states and named views readable
# ---------------------------------------------------------------------- #
def _asUuid(value):
    from uuid import UUID, uuid4
    if isinstance(value, UUID):
        return value
    try:
        return UUID(str(value))
    except (ValueError, AttributeError, TypeError):
        return uuid4()


def _cameraText(value) -> str:
    """Older saves kept the camera as a dict or as a JSON string."""
    if not value:
        return ''
    if isinstance(value, str):
        return value
    try:
        return json.dumps(value)
    except (TypeError, ValueError):
        return ''


def normalizeDisplayState(raw) -> Optional[DisplayState]:
    """Return a DisplayState from today's object or from an older shape
    (a mapping with ``visibleGraphics`` as a list or a whitespace string and
    ``camera`` / ``cameraJson`` as a dict or a string). None when unusable."""
    if isinstance(raw, DisplayState):
        return raw
    if not isinstance(raw, dict):
        return None
    name = raw.get('name')
    if not name:
        return None
    graphics = raw.get('visibleGraphics', raw.get('graphics', []))
    if isinstance(graphics, str):
        graphics = graphics.split()
    uids = []
    for item in graphics or []:
        try:
            from uuid import UUID
            uids.append(item if isinstance(item, UUID) else UUID(str(item)))
        except (ValueError, TypeError):
            continue
    return DisplayState(
        uuid=_asUuid(raw.get('uuid')), name=str(name), visibleGraphics=uids,
        cameraJson=_cameraText(raw.get('cameraJson', raw.get('camera'))))


def loadDisplayStates(manager=ResultsWorkspaceStateManager) -> list:
    """All readable display states; one bad record never hides the others."""
    try:
        records = list(manager.displayStates())
    except Exception:
        logger.debug('scenes page: display states unreadable', exc_info=True)
        from foamflow.view.results.graphics import results_notice
        results_notice.tellOnce('The saved display states could not be read.')
        return []
    out = []
    for record in records:
        state = normalizeDisplayState(record)
        if state is not None:
            out.append(state)
    return out


def loadScenes(manager=ResultsWorkspaceStateManager) -> list:
    try:
        return [s for s in manager.scenes() if isinstance(s, Scene)]
    except Exception:
        logger.debug('scenes page: scenes unreadable', exc_info=True)
        from foamflow.view.results.graphics import results_notice
        results_notice.tellOnce('The saved scenes could not be read.')
        return []


def loadNamedViews(renderOptions) -> dict:
    """``views.named`` of a graphic: name -> camera dict. Older saves hold a
    JSON object whose values are dicts or JSON strings; anything else is
    skipped. A missing or damaged value gives {}."""
    try:
        data = json.loads((renderOptions or {}).get('views.named', '{}') or '{}')
    except (ValueError, TypeError, AttributeError):
        return {}
    if not isinstance(data, dict):
        return {}
    views = {}
    for name, camera in data.items():
        if isinstance(camera, str):
            try:
                camera = json.loads(camera)
            except ValueError:
                continue
        if isinstance(camera, dict):
            views[str(name)] = camera
    return views


# ---------------------------------------------------------------------- #
# The page
# ---------------------------------------------------------------------- #
class ScenesPage(QWidget):
    """Saved scenes / Scene tools / Screenshot over the workspace and view."""

    def __init__(self, workspace, parent=None):
        super().__init__(parent)
        self.setObjectName('results.scenes.page')
        self._workspace = workspace
        self._toolButtons: dict[str, QWidget] = {}
        self._pending: dict[str, Callable] = {}
        self._syncing = False
        self._cameraPreview = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        self._tabs = QTabWidget()
        self._tabs.setObjectName('results.scenes.tabs')
        layout.addWidget(self._tabs)
        self._tabs.addTab(self._scrolled(self._buildSaved()), self.tr(TAB_TITLES['saved']))
        self._tabs.addTab(self._scrolled(self._buildTools()), self.tr(TAB_TITLES['tools']))
        self._tabs.addTab(self._scrolled(self._buildShot()), self.tr(TAB_TITLES['shot']))
        self._compactShot()
        fitResultsPage(self)       # 420 px panel: combos elide, rows wrap (UI-F-016..033)
        self._tabs.currentChanged.connect(self._onTabChanged)
        self._pendingTimer = QTimer(self)
        self._pendingTimer.setSingleShot(True)
        self._pendingTimer.setInterval(350)
        self._pendingTimer.timeout.connect(self.flushPending)
        self._applyStyle()
        try:
            from foamflow.view.theming import themeManager
            themeManager.themeChanged.connect(self._applyStyle)  # bound: dies with the page
        except Exception:
            logger.debug('__init__: ignored', exc_info=True)
        self.refresh()

    # -- helpers -------------------------------------------------------- #
    @staticmethod
    def _scrolled(widget) -> QScrollArea:
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setFrameShape(QFrame.Shape.NoFrame)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)  # content fits
        area.setWidget(widget)
        return area

    def _button(self, name, text, slot) -> QPushButton:
        button = QPushButton(text)
        button.setObjectName(name)
        button.clicked.connect(lambda _c=False: slot())
        return button

    def _view(self):
        """The displayed GraphicView, or None after the workspace explained."""
        try:
            return self._workspace._currentViewOrWarn()
        except Exception:
            logger.debug('scenes page: no view', exc_info=True)
            return None

    def _quietView(self):
        """The displayed view without any message (for syncing controls)."""
        try:
            return self._workspace._viewport.currentView()
        except Exception:
            return None

    def _fire(self, owner, name, *args) -> bool:
        """Call ``owner.<name>(*args)``, the original slot. False if absent."""
        slot = getattr(owner, name, None)
        if slot is None:
            return False
        slot(*args)
        return True

    def _viaWorkspace(self, name, *args) -> bool:
        return self._fire(self._workspace, name, *args)

    def _viaView(self, name, *args) -> bool:
        view = self._view()
        return view is not None and self._fire(view, name, *args)

    def _later(self, key: str, fn: Callable) -> None:
        """Coalesce rapid edits (sliders, spin boxes, text) into one write."""
        self._pending[key] = fn
        self._pendingTimer.start()

    def flushPending(self) -> None:
        pending, self._pending = self._pending, {}
        for fn in pending.values():
            try:
                fn()
            except Exception:
                logger.exception('scenes page: scene tool update failed')

    @staticmethod
    def _tokenHex(key: str, fallback: str) -> str:
        try:
            from foamflow.view.theming import themeManager
            if themeManager.tokens() is not None:
                return themeManager.colorHex(key)
        except Exception:
            logger.debug('_tokenHex: ignored', exc_info=True)
        return fallback

    def _applyStyle(self):
        t = self._tokenHex
        accent, accentText = t('accent', 'palette(highlight)'), t('accent.text', 'palette(highlighted-text)')
        border, muted = t('card.border', 'palette(mid)'), t('text.muted', 'palette(placeholder-text)')
        self.setStyleSheet(
            f'QFrame[sceneCard="true"] {{ border: 1px solid {border}; border-radius: 8px;'
            f' background: {t("card.bg", "palette(base)")}; }}'
            f' QWidget[sceneHead="true"] {{ background: {t("bg.elevated2", "palette(alternate-base)")};'
            f' border-top-left-radius: 8px; border-top-right-radius: 8px; }}'
            f' QLabel[muted="true"] {{ color: {muted}; }}'
            f' QLabel[sceneChip="true"] {{ border: 1px solid {t("chip.border", border)}; border-radius: 4px;'
            f' padding: 1px 6px; background: {t("chip.bg", "transparent")}; color: {muted}; }}'
            f' QLabel[sceneChip="true"][saved="true"] {{ background: {accent}; border-color: {accent};'
            f' color: {accentText}; }}'
            f' QPushButton[sceneAdd="true"] {{ border: 1px dashed {border}; border-radius: 8px;'
            f' padding: 8px; background: transparent; }}'
            f' QPushButton[seg="true"]:checked {{ background: {accent}; color: {accentText}; }}')

    # -- tabs ----------------------------------------------------------- #
    def showTab(self, name: str) -> bool:
        if name not in TABS:
            return False
        self._tabs.setCurrentIndex(TABS.index(name))
        if name == 'saved':
            self.refresh()
        elif name == 'tools':
            self.syncTools()
        return True

    def currentTab(self) -> str:
        return TABS[self._tabs.currentIndex()]

    def _onTabChanged(self, index):
        if 0 <= index < len(TABS) and TABS[index] == 'saved':
            self.refresh()
        elif 0 <= index < len(TABS) and TABS[index] == 'tools':
            self.syncTools()
        elif 0 <= index < len(TABS) and TABS[index] == 'shot':
            self._updateShotFile()

    def showEvent(self, event):
        super().showEvent(event)
        if self.currentTab() == 'tools':
            self.syncTools()

    # -- Saved scenes --------------------------------------------------- #
    def entries(self) -> list:
        """The one list: (kind, key, name, origin, graphics, camera, look,
        payload) for every scene, display state and named view."""
        from foamflow.view.results.graphics import scene_tools as st
        out = []
        for scene in loadScenes():
            camera, look = st.splitSceneCamera(scene.cameraJson)
            out.append(('scene', str(scene.uuid), scene.name, self.tr('saved scene'),
                        [m.graphicUuid for m in scene.members], camera, look, scene))
        for state in loadDisplayStates():
            camera, _look = st.splitSceneCamera(state.cameraJson)
            out.append(('state', str(state.uuid), state.name, self.tr('was a Display State'),
                        list(state.visibleGraphics), camera, {}, state))
        for name, camera in self._namedViews().items():
            out.append(('view', name, name,
                        self.tr('was a named view (View Settings › Views)'),
                        [], camera, {}, camera))
        return out

    def refresh(self):
        """Rebuild the Saved scenes cards from the stores."""
        self._clear(self._cards)
        entries = self.entries()
        for entry in entries:
            self._cards.addWidget(self._entryCard(*entry))
        if not entries:
            empty = QLabel(self.tr('No saved scenes yet.'))
            empty.setObjectName('results.scenes.saved.empty')
            empty.setProperty('muted', True)
            self._cards.addWidget(empty)

    @staticmethod
    def _clear(layout):
        while layout.count():
            item = layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()

    def _buildSaved(self) -> QWidget:
        root = QWidget()
        outer = QVBoxLayout(root)
        intro = QLabel(self.tr(
            'A <b>scene</b> is a saved look: which graphics are shown and how, and '
            'from where. An <b>image</b> is a file made from a scene, a graphic or a '
            'plot. Display States and named views become scenes that hold less.'))
        intro.setObjectName('results.scenes.saved.intro')
        intro.setWordWrap(True)
        intro.setProperty('muted', True)
        outer.addWidget(intro)
        host = QWidget()
        self._cards = QVBoxLayout(host)
        self._cards.setContentsMargins(0, 0, 0, 0)
        self._cards.setSpacing(12)
        outer.addWidget(host)
        add = self._button('results.scenes.saved.saveScene',
                           self.tr('＋ Save the current view as a scene'), self.saveScene)
        add.setProperty('sceneAdd', True)
        outer.addWidget(add)
        outer.addStretch(1)
        return root

    def _graphicName(self, uid) -> str:
        resolve = getattr(self._workspace, '_resolveGraphic', None)
        if resolve is not None:
            try:
                graphic = resolve(_asUuid(uid))     # a static method: passing the page as well failed every time
                if graphic is not None and getattr(graphic, 'name', ''):
                    return graphic.name
            except Exception:
                logger.debug('_graphicName: ignored', exc_info=True)
        return self.tr('a deleted graphic')     # RG-108: never its internal number

    def _entryCard(self, kind, key, title, origin, graphics, camera, look, payload) -> QWidget:
        from foamflow.view.results.graphics import scene_tools as st
        prefix = {'scene': 'scene', 'state': 'displayState', 'view': 'view'}[kind]
        name = f'results.scenes.{prefix}.{key}'
        frame = QFrame()
        frame.setObjectName(name)
        frame.setProperty('sceneCard', True)
        frame.setProperty('sceneKind', kind)
        box = QVBoxLayout(frame)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(0)
        head = QWidget()
        head.setProperty('sceneHead', True)
        headRow = QHBoxLayout(head)
        headRow.setContentsMargins(10, 6, 10, 6)
        label = QLabel(title)
        label.setObjectName(name + '.title')
        font = label.font()
        font.setBold(True)
        label.setFont(font)
        headRow.addWidget(label, 1)
        source = QLabel(origin)
        source.setObjectName(name + '.from')
        source.setProperty('muted', True)
        headRow.addWidget(source)
        box.addWidget(head)

        chipHost = QWidget()                        # RG-108: both rows wrap in a narrow panel
        chips = WrapRowLayout(chipHost, spacing=3)
        chips.setContentsMargins(10, 6, 10, 6)
        saved = st.savedAttributes(kind, graphics, camera, look)
        for attr, text in st.SCENE_ATTRIBUTES:
            on = bool(saved[attr])
            chip = QLabel(('✓ ' if on else '· ') + self.tr(text))
            chip.setObjectName(f'{name}.chip.{attr}')
            chip.setProperty('sceneChip', True)
            chip.setProperty('saved', on)
            chip.setToolTip(self.tr('Saved in this scene') if on
                            else self.tr('Not saved: the current setting is kept'))
            chips.addWidget(chip)
        chips.addStretch(1)
        box.addWidget(chipHost)

        about, buttonHost = QHBoxLayout(), QWidget()
        about.setContentsMargins(10, 4, 10, 0)
        row = WrapRowLayout(buttonHost, spacing=4)
        row.setContentsMargins(10, 4, 10, 8)
        if graphics:
            text = self.tr('Graphics: ') + ', '.join(self._graphicName(u) for u in graphics)
        else:
            text = self.tr('Camera only')
        if kind == 'scene':
            thumb = self._sceneThumbLabel(name, payload)
            if thumb is not None:
                about.addWidget(thumb)
        shown = QLabel(text)
        shown.setWordWrap(True)
        shown.setObjectName(name + '.graphics')
        shown.setProperty('muted', True)
        about.addWidget(shown, 1)
        apply_, update, image, delete = self._entryActions(kind, key, payload)
        row.addWidget(self._button(name + '.apply', self.tr('Apply'), apply_))
        row.addWidget(self._button(name + '.update', self.tr('Update from view'), update))
        row.addWidget(self._button(name + '.image', self.tr('Save image'),
                                   lambda: self._imageOf(apply_)))
        if delete is not None:
            row.addWidget(self._button(name + '.delete', self.tr('Delete'), delete))
        if kind == 'scene':   # P4 SCN-04: rename and duplicate
            from foamflow.view.results.workspace.scene_manage import addSceneCardButtons
            addSceneCardButtons(self, row, name, payload)
        box.addLayout(about)
        box.addWidget(buttonHost)
        return frame

    def _entryActions(self, kind, key, payload):
        if kind == 'scene':
            ref = self._ref(ResultsCategory.SCENES, payload.name, 'scene', payload, payload.uuid)
            return (lambda: self.applyScene(payload),
                    lambda: self._updateScene(payload, ref),
                    None,
                    lambda: self._deleteThen('_deleteScene', payload))
        if kind == 'state':
            ref = self._ref(ResultsCategory.DISPLAY_STATES, payload.name,
                            'display-state', payload, payload.uuid)
            return (lambda: self._viaWorkspace('_applyDisplayState', payload),
                    lambda: self._updateThenRefresh(ref),
                    None,
                    lambda: self._deleteThen('_deleteDisplayState', payload))
        return (lambda: self._applyCamera(payload),
                lambda: self._updateNamedView(key),
                None, None)

    def _ref(self, category, title, kind, payload, uid) -> ResultsObjectRef:
        return ResultsObjectRef(category=category, title=title, kind=kind,
                                uid=uid, checkable=False, payload=payload)

    def applyScene(self, scene: Scene) -> list:
        """Graphics, opacity and camera through the workspace's own
        ``_openScene``; then the colour scale, background, lights and
        annotations the scene saved.  A scene with no graphics is camera-only."""
        from foamflow.view.results.graphics import scene_tools as st
        camera, look = st.splitSceneCamera(scene.cameraJson)
        if scene.members:
            self._viaWorkspace('_openScene', scene)
        elif camera:
            self._applyCamera(camera)
        if not look:
            return []
        view = self._quietView()
        try:
            return st.applyLook(view, look)
        except Exception:
            logger.exception('scenes page: scene look not applied')
            return []

    def _captureInto(self, scene: Scene, uids=None) -> None:
        """Live members (visibility, opacity), camera and look of the view."""
        from foamflow.view.results.graphics import scene_tools as st
        view = self._quietView()
        if uids is None:
            uids = [m.graphicUuid for m in scene.members]
        old = {m.graphicUuid: m for m in scene.members}
        members = st.captureMembers(view, uids) if view is not None else []
        scene.members = members or [old.get(u) for u in uids if old.get(u)]
        camera = None
        try:
            camera = self._workspace._viewport.serializeCamera()
        except Exception:
            logger.debug('scenes page: camera unreadable', exc_info=True)
        if camera is None:
            camera, _look = st.splitSceneCamera(scene.cameraJson)
        look = {}
        if view is not None:
            try:
                look = st.captureLook(view)
            except Exception:
                logger.debug('scenes page: look unreadable', exc_info=True)
                from foamflow.view.results.graphics import results_notice
                results_notice.tell('The scene look could not be read; the saved look is kept.')
                look = st.splitSceneCamera(scene.cameraJson)[1]
        scene.cameraJson = st.joinSceneCamera(camera, look)

    def saveScene(self):
        """'＋ Save the current view as a scene': the workspace's own save
        (name prompt, checks), then the new scene is completed with the live
        opacity, colour scale, background, lights and annotations."""
        before = {s.uuid for s in loadScenes()}
        self._viaWorkspace('_saveActiveWindowAsScene')
        for scene in loadScenes():
            if scene.uuid in before:
                continue
            try:
                self._captureInto(scene)
                _gclient.scene_update(scene)   # results.scenes.update
                self._storeSceneThumb(scene)
            except Exception as exc:
                logger.exception('scenes page: new scene not completed')
                showNotSaved(self, exc)
        self.refresh()

    def _storeSceneThumb(self, scene: Scene) -> None:
        """First-frame thumbnail of the view the scene was saved from (PKG-12)."""
        view = self._quietView()
        if view is None:
            return
        try:
            from foamflow.view.results.workspace import saved_thumbs
            saved_thumbs.storeFromRenderWindow(
                saved_thumbs.sceneKey(scene.uuid), view._view.renderer().GetRenderWindow())
            from foamflow.view.results.workspace.images_page import dropThumbnails
            dropThumbnails('scene:' + str(scene.uuid))
        except Exception:
            logger.debug('scenes page: scene thumbnail not stored', exc_info=True)

    def _sceneThumbLabel(self, name: str, scene) -> Optional[QLabel]:
        from foamflow.view.results.workspace import saved_thumbs
        image = saved_thumbs.loadThumb(saved_thumbs.sceneKey(scene.uuid))
        if image is None:
            return None
        label = QLabel()
        label.setObjectName(name + '.thumb')
        label.setPixmap(QPixmap.fromImage(image).scaled(
            84, 50, Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation))
        label.setToolTip(self.tr('First frame of this scene when it was saved'))
        return label

    def _namedViews(self) -> dict:
        try:
            view = self._workspace._viewport.currentView()
            graphic = getattr(view, '_graphic', None)
            return loadNamedViews(getattr(graphic, 'renderOptions', None))
        except Exception:
            return {}

    def _applyCamera(self, camera: dict):
        view = self._view()
        if view is None:
            return
        view._sceneManager.restoreCamera(camera)
        view._view.refresh()

    def _updateNamedView(self, viewName: str):
        view = self._view()
        graphic = getattr(view, '_graphic', None)
        if view is None or graphic is None:
            return
        views = loadNamedViews(graphic.renderOptions)
        views[viewName] = view._sceneManager.serializeCamera()
        graphic.renderOptions['views.named'] = json.dumps(views)
        from foamflow.commands.results_graphics import client as _gc   # results.graphic_edit.save
        _gc.save(graphic)
        self.refresh()

    def _updateScene(self, scene: Scene, ref):
        """Replace the scene's members, camera and look with the displayed
        ones, then persist through the workspace's own update action."""
        try:
            uids = self._workspace._activeGraphicUidsOrWarn()
            if not uids:
                return
            self._captureInto(scene, uids)
            self._storeSceneThumb(scene)
        except Exception:
            logger.exception('scenes page: scene update failed')
            return
        self._updateThenRefresh(ref)

    def _updateThenRefresh(self, ref):
        self._viaWorkspace('_updateRef', ref)
        self.refresh()

    def _deleteThen(self, name, payload):
        self._viaWorkspace(name, payload)
        self.refresh()

    def _imageOf(self, apply: Callable[[], object]):
        apply()
        self._viaWorkspace('_takeScreenshot')

    # -- Scene tools ---------------------------------------------------- #
    def _group(self, outer, key, title) -> QFormLayout:
        box = QGroupBox(self.tr(title))
        box.setObjectName(f'results.scenes.tools.{key}')
        form = QFormLayout(box)
        outer.addWidget(box)
        self._toolGroups[key] = box
        return form

    def _reg(self, key, widget):
        widget.setObjectName(f'results.scenes.tool.{key}')
        self._toolButtons[key] = widget
        return widget

    def _seg(self, items, slot, checkable=True) -> tuple:
        """A segmented row: items are (key, label); slot(key) on click."""
        row = QWidget()
        lay = WrapRowLayout(row, spacing=6)    # wraps in a narrow sheet
        lay.setSpacing(0)
        group = QButtonGroup(row)
        group.setExclusive(checkable)
        buttons = {}
        for key, label, name in items:
            button = QPushButton(label)
            self._reg(name, button)
            button.setProperty('seg', True)
            button.setCheckable(checkable)
            group.addButton(button)
            button.clicked.connect(lambda _c=False, k=key: slot(k))
            lay.addWidget(button)
            buttons[key] = button
        lay.addStretch(1)
        return row, buttons

    def _check(self, key, text, slot) -> QCheckBox:
        box = self._reg(key, WrapCheckBox(self.tr(text)))   # its text wraps when narrow
        box.toggled.connect(lambda on: None if self._syncing else slot(on))
        return box

    def _info(self, key, text) -> QLabel:
        label = self._reg(key, QLabel(text))
        label.setProperty('muted', True)
        label.setWordWrap(True)
        return label

    def _spin(self, key, cls, lo, hi, step, suffix='', decimals=None):
        spin = self._reg(key, cls())
        if decimals is not None:
            spin.setDecimals(decimals)
        spin.setRange(lo, hi)
        spin.setSingleStep(step)
        if suffix:
            spin.setSuffix(suffix)
        return spin

    def _buildTools(self) -> QWidget:
        from foamflow.view.results.graphics import scene_tools as st
        self._toolGroups: dict[str, QGroupBox] = {}
        root = QWidget()
        outer = QVBoxLayout(root)
        tr = self.tr

        # Views and camera
        form = self._group(outer, 'views', 'Views and camera')
        labels = {'+x': '+X', '-x': '−X', '+y': '+Y', '-y': '−Y',
                  '+z': '+Z', '-z': '−Z', 'iso': 'ISO'}
        row, _b = self._seg([(k, labels[k], f'view{k}') for k in STANDARD_VIEWS],
                            lambda k: self._viaView('_setStandardView', k), checkable=False)
        form.addRow(tr('View'), row)
        self._parallel = self._check('parallel', 'Parallel (orthographic)', self._setParallel)
        form.addRow(tr('Projection'), self._parallel)
        saved = QWidget()
        lay = WrapRowLayout(saved, spacing=6)    # wraps in a narrow sheet
        lay.addWidget(self._reg('saveView', self._button('', tr('Save view…'), self._saveView)))
        lay.addWidget(self._reg('restoreView', self._button('', tr('Restore ▾'), self._restoreMenu)))
        lay.addStretch(1)
        form.addRow(tr('Saved views'), saved)
        row, self._mouseButtons = self._seg(
            [('FLUENT', tr('Standard'), 'mouseFluent'), ('PARAVIEW', tr('Left-drag modifiers'), 'mouseParaview')],
            self._mouse)
        form.addRow(tr('Mouse mapping'), row)
        self._mouseInfo = self._info('mouseInfo', tr('Standard mouse buttons'))
        form.addRow(tr('Buttons'), self._mouseInfo)

        # Lights
        form = self._group(outer, 'lights', 'Lights')
        self._headlight = self._slider('headlight', form, tr('Headlight'))
        self._ambient = self._slider('ambient', form, tr('Ambient'))

        # Background
        form = self._group(outer, 'background', 'Background')
        row, self._bgButtons = self._seg(
            [('default', tr('Default'), 'bg.default'), ('gradient', tr('Gradient'), 'bg.gradient'),
             ('white-paper', tr('White paper'), 'bg.paper')], self._setBackgroundStyle)
        form.addRow(tr('Style'), row)
        colours = QWidget()
        lay = WrapRowLayout(colours, spacing=6)    # wraps in a narrow sheet
        from foamflow.view.widgets.colour_field import ColourSwatch
        self._bg1 = self._reg('bg1', ColourSwatch('', '#000000'))
        self._bg1.setToolTip(tr('Bottom colour'))
        self._bg1.colorChanged.connect(lambda c: self._backgroundPicked(0, c))
        self._bg2 = self._reg('bg2', ColourSwatch('', '#000000'))
        self._bg2.setToolTip(tr('Top colour'))
        self._bg2.colorChanged.connect(lambda c: self._backgroundPicked(1, c))
        lay.addWidget(self._bg1)
        lay.addWidget(self._bg2)
        lay.addStretch(1)
        self._bgColours = colours
        self._bgColourValues = [(0.32, 0.34, 0.43), (0.75, 0.78, 0.82)]
        form.addRow(tr('Colours'), colours)
        self._bgForm = form

        # Annotations
        form = self._group(outer, 'annotations', 'Annotations')
        self._annText = self._reg('annText', QPlainTextEdit())
        self._annText.setFixedHeight(self._annText.fontMetrics().lineSpacing() * 3 + 14)
        self._annText.textChanged.connect(
            lambda: None if self._syncing else self._later('ann', self.applyAnnotationText))
        form.addRow(tr('Text'), self._annText)
        form.addRow(tr('Format'), self._info('annFormat', tr('One per line: text | corner | size')))
        from .scene_callouts import install as _installCallouts   # P4 SCN-12
        _installCallouts(self, form)
        self._ruler = self._check('ruler', 'Show a scale bar', lambda _on: self._writeAnnotations())
        form.addRow(tr('Scale ruler'), self._ruler)
        self._logo = self._check('logo', 'Show a logo image', lambda _on: self._writeAnnotations())
        form.addRow(tr('Logo'), self._logo)
        self._logoCorner = self._corners('logoCorner', lambda: self._writeAnnotations())
        form.addRow(tr('Logo corner'), self._logoCorner)
        self._logoFile = self._reg('logoFile', self._button('', tr('Choose image…'), self._chooseLogo))
        self._logoPath = ''
        form.addRow(tr('Logo file'), self._logoFile)
        stamp = QWidget()
        lay = WrapRowLayout(stamp, spacing=6)    # wraps in a narrow sheet
        self._stampCase = self._check('stampCase', 'Case name', lambda _on: self._writeStamp())
        self._stampTime = self._check('stampTime', 'Time', lambda _on: self._writeStamp())
        lay.addWidget(self._stampCase)
        lay.addWidget(self._stampTime)
        lay.addStretch(1)
        form.addRow(tr('Stamp'), stamp)
        self._stampCorner = self._corners('stampCorner', lambda: self._writeStamp())
        form.addRow(tr('Stamp corner'), self._stampCorner)
        from .scene_notes import install as _installNotes; _installNotes(self, form)  # noqa: E702  RG-106
        self._annForm = form

        # Mirror and periodic repeats
        form = self._group(outer, 'repeats', 'Mirror and periodic repeats')
        self._mirror = self._check('mirror', 'Mirror the scene in a plane',
                                   lambda _on: self._writeRepeats())
        form.addRow(tr('Mirror'), self._mirror)
        self._mirrorOrigin = self._vector('mirrorOrigin', (0.0, 0.0, 0.0))
        form.addRow(tr('Origin'), self._mirrorOrigin)
        self._mirrorNormal = self._vector('mirrorNormal', (0.0, 1.0, 0.0))
        form.addRow(tr('Normal'), self._mirrorNormal)
        self._periodic = self._check('periodic', 'Repeat around an axis',
                                     lambda _on: self._writeRepeats())
        form.addRow(tr('Periodic'), self._periodic)
        self._copies = self._spin('copies', QSpinBox, 1, 360, 1)
        self._copies.setValue(3)
        self._copies.valueChanged.connect(lambda _v: self._repeatsLater())
        form.addRow(tr('Copies'), self._copies)
        row, self._axisButtons = self._seg(
            [(a, a, f'axis.{a}') for a in ('X', 'Y', 'Z')], lambda _a: self._writeRepeats())
        form.addRow(tr('Axis'), row)
        self._angle = self._spin('angle', QDoubleSpinBox, 0.0, 360.0, 5.0, '°', 2)
        self._angle.setValue(60.0)
        self._angle.valueChanged.connect(lambda _v: self._repeatsLater())
        form.addRow(tr('Sector angle'), self._angle)
        self._repeatsForm = form

        # Viewports
        form = self._group(outer, 'viewports', 'Viewports')
        row, self._layoutButtons = self._seg(
            [(k, tr(n), f'vpl.{k}') for k, n in st.VIEWPORT_LAYOUTS], lambda _k: self._writeViewports())
        form.addRow(tr('Layout'), row)
        self._link = self._check('link', 'Link the cameras', lambda _on: self._writeViewports())
        form.addRow(tr('Cameras'), self._link)
        form.addRow(tr('Per viewport'), self._info(
            'perViewport', tr('Each graphic’s Display tab picks its viewports')))

        # Camera animation
        form = self._group(outer, 'cameraAnimation', 'Camera animation')
        self._keyViewsHost = QWidget()
        self._keyViewsLayout = WrapRowLayout(self._keyViewsHost, spacing=6)
        self._keyViewBoxes: dict[str, QCheckBox] = {}
        form.addRow(tr('Key views'), self._keyViewsHost)
        self._camDuration = self._spin('camDuration', QDoubleSpinBox, 0.1, 3600.0, 1.0, ' s', 1)
        self._camDuration.setValue(4.0)
        form.addRow(tr('Duration'), self._camDuration)
        self._camFps = self._spin('camFps', QSpinBox, 1, 120, 1, ' fps')
        self._camFps.setValue(24)
        form.addRow(tr('Frame rate'), self._camFps)
        make = QWidget()
        lay = WrapRowLayout(make, spacing=6)    # wraps in a narrow sheet
        lay.addWidget(self._reg('camPreview', self._button('', tr('▶ Preview'), self.previewCameraPath)))
        lay.addWidget(self._reg('camSave', self._button('', tr('Save as animation'), self.saveCameraAnimation)))
        lay.addStretch(1)
        form.addRow(tr('Make it'), make)

        # Time toolbar
        form = self._group(outer, 'timeToolbar', 'Time toolbar')
        self._tfps = self._spin('tfps', QSpinBox, 1, 60, 1, ' fps')
        self._tfps.setValue(15)
        self._tfps.valueChanged.connect(
            lambda v: None if self._syncing else self._controllerCall('setFps', float(v)))
        form.addRow(tr('Playback'), self._tfps)
        self._tloop = self._check('tloop', 'Start again at the end',
                                  lambda on: self._controllerCall('setLoop', on))
        form.addRow(tr('Loop'), self._tloop)
        self._tfollow = self._check('tfollow', 'Follow solver: jump to new times',
                                    lambda on: self._controllerCall('setFollowLatest', on))
        self._tfollow.setToolTip(tr('Jump to each new time while the solver runs'))
        form.addRow(tr('Follow latest'), self._tfollow)
        self._orbitFrames = self._spin('orbitFrames', QSpinBox, 10, 3600, 10, tr(' frames per turn'))
        self._orbitFrames.setValue(120)
        self._orbitFrames.valueChanged.connect(
            lambda v: None if self._syncing else self._later('orbit', lambda: self._saveOrbitFrames(v)))
        form.addRow(tr('Orbit'), self._orbitFrames)
        sweep = QWidget()
        lay = WrapRowLayout(sweep, spacing=6)    # wraps in a narrow sheet
        lay.addWidget(QLabel(tr('plane clip along')))
        self._sweepAxis = self._reg('sweepAxis', QComboBox())
        for axis in ('X', 'Y', 'Z'):
            self._sweepAxis.addItem(axis, axis)
        lay.addWidget(self._sweepAxis)
        self._sweepSteps = self._spin('sweepSteps', QSpinBox, 2, 10000, 5)
        self._sweepSteps.setValue(60)
        lay.addWidget(self._sweepSteps)
        lay.addWidget(QLabel(tr('steps')))
        lay.addStretch(1)
        form.addRow(tr('Sweep'), sweep)
        buttons = QWidget()
        lay = WrapRowLayout(buttons, spacing=6)    # wraps in a narrow sheet
        lay.addWidget(self._reg('record', self._button('', tr('● Record'),
                                                       lambda: self._timeToolbarClick('_recordButton'))))
        lay.addWidget(self._reg('orbit', self._button('', tr('Orbit'), self.runOrbit)))
        lay.addWidget(self._reg('sweep', self._button('', tr('Sweep'), self.runSweep)))
        lay.addWidget(self._reg('camera', self._button('', tr('Camera'),
                                                       lambda: self._timeToolbarClick('_cameraButton'))))
        lay.addStretch(1)
        form.addRow(tr('Buttons'), buttons)

        # Publication preset
        form = self._group(outer, 'publication', 'Publication preset')
        form.addRow(tr('Apply'), self._reg('publication', self._button(
            '', tr('Publication preset'), lambda: self._viaView('_applyPublicationPreset'))))
        form.addRow('', self._reg('publicationUndo', self._button(
            '', tr('Undo publication preset'), lambda: self._viaView('_undoPublicationPreset'))))
        form.addRow(tr('Sets'), self._info('publicationInfo', tr(
            'White background, no mesh lines, legends upright beside the model')))
        outer.addStretch(1)
        # long form rows put the field under the label, combos give way:
        # the tools must fit the floating sheet without a sideways scroll
        fitFormsAndCombos(root)
        self._updateToolVisibility()
        return root

    def _slider(self, key, form, label) -> QSlider:
        from PySide6.QtCore import Qt
        holder = QWidget()
        lay = QHBoxLayout(holder)
        lay.setContentsMargins(0, 0, 0, 0)
        slider = self._reg(key, QSlider(Qt.Orientation.Horizontal))
        slider.setRange(0, 20)          # 0..1 in steps of 0.05
        slider.setSingleStep(1)
        value = QLabel('')
        value.setObjectName(f'results.scenes.tool.{key}.value')
        value.setMinimumWidth(34)
        slider.valueChanged.connect(lambda v, lab=value: lab.setText(f'{v * 0.05:.2f}'))
        slider.valueChanged.connect(lambda _v: None if self._syncing else self._lightsChanged())
        lay.addWidget(slider, 1)
        lay.addWidget(value)
        form.addRow(label, holder)
        return slider

    def _corners(self, key, slot) -> QComboBox:
        from foamflow.view.results.graphics import scene_tools as st
        combo = self._reg(key, QComboBox())
        for corner, label in st.CORNERS:
            combo.addItem(self.tr(label), corner)
        combo.currentIndexChanged.connect(lambda _i: None if self._syncing else slot())
        return combo

    def _vector(self, key, default) -> QWidget:
        holder = QWidget()
        holder.setObjectName(f'results.scenes.tool.{key}')
        lay = QHBoxLayout(holder)
        lay.setContentsMargins(0, 0, 0, 0)
        spins = []
        for axis, value in zip('xyz', default):
            spin = QDoubleSpinBox()
            spin.setObjectName(f'results.scenes.tool.{key}.{axis}')
            spin.setRange(-1.0e9, 1.0e9)
            spin.setDecimals(4)
            spin.setValue(value)
            spin.valueChanged.connect(lambda _v: self._repeatsLater())
            lay.addWidget(spin)
            spins.append(spin)
        holder.spins = spins
        return holder

    @staticmethod
    def _vectorValue(holder) -> tuple:
        return tuple(s.value() for s in holder.spins)

    @staticmethod
    def _setVector(holder, values):
        for spin, value in zip(holder.spins, values):
            spin.setValue(float(value))

    def _updateToolVisibility(self):
        self._bgForm.setRowVisible(self._bgColours, self._bgButtons['gradient'].isChecked())
        logo = self._logo.isChecked()
        self._annForm.setRowVisible(self._logoCorner, logo)
        self._annForm.setRowVisible(self._logoFile, logo)
        self._repeatsForm.setRowVisible(self._mirrorOrigin, self._mirror.isChecked())
        self._repeatsForm.setRowVisible(self._mirrorNormal, self._mirror.isChecked())
        periodic = self._periodic.isChecked()
        self._repeatsForm.setRowVisible(self._copies, periodic)
        self._repeatsForm.setRowVisible(self._axisButtons['X'].parentWidget(), periodic)
        self._repeatsForm.setRowVisible(self._angle, periodic)

    def syncTools(self):
        """Load every Scene tools control from the displayed view."""
        from foamflow.base.graphic import props_xml as P
        from foamflow.view.results.graphics import scene_tools as st
        view = self._quietView()
        graphic = getattr(view, '_graphic', None)
        props = getattr(graphic, 'renderOptions', None) or {}
        self._syncing = True
        try:
            for key in ('annotations', 'repeats', 'viewports', 'cameraAnimation',
                        'timeToolbar', 'publication'):
                self._toolGroups[key].setEnabled(graphic is not None)
                self._toolGroups[key].setToolTip(
                    '' if graphic is not None else self.tr('Display a Graphics object first.'))
            renderer = st._sceneRenderer(view) if view is not None else None
            try:
                from foamflow.base.render.camera_lens import userParallel   # a straight view is flat by itself
                parallel = userParallel(renderer.GetActiveCamera())
            except Exception:
                parallel = P.getBool(props, 'views.parallel')
            self._parallel.setChecked(parallel)
            try:
                from foamflow.view.results.graphics import interactor_styles
                preset = interactor_styles.currentPreset()
                fluent = preset == interactor_styles.FLUENT
            except Exception:
                fluent = True
            self._mouseButtons['FLUENT' if fluent else 'PARAVIEW'].setChecked(True)
            self._mouseInfo.setText(self.tr('Standard mouse buttons') if fluent
                                    else self.tr('Left drag rotates, Shift pans, Ctrl dollies'))
            look = {}
            if view is not None:
                try:
                    look = st.captureLook(view)
                except Exception:
                    look = {}
            lights = look.get('lights') or {}
            self._headlight.setValue(round(float(lights.get(
                'headlight', P.getFloat(props, 'lights.headlight', 1.0))) / 0.05))
            self._ambient.setValue(round(float(lights.get(
                'ambient', P.getFloat(props, 'lights.ambient', 0.0))) / 0.05))
            background = look.get('background') or {}
            preset = props.get('scene.background', '') or 'default'
            preset = preset if preset in self._bgButtons else 'default'
            self._bgButtons[preset].setChecked(True)
            if background:
                self._bgColourValues = [tuple(background['color1']), tuple(background['color2'])]
            self._paintSwatches()
            data = st.annotationData(graphic) if graphic is not None else {}
            self._annItems = list(data.get('texts', []))
            self._annText.setPlainText(st.formatAnnotationLines(self._annItems))
            from .scene_callouts import sync as _syncCallouts   # P4 SCN-12
            _syncCallouts(self, data)
            self._ruler.setChecked(bool(data.get('ruler')))
            self._logoPath = data.get('logo') or data.get('logoFile') or ''
            self._logo.setChecked(bool(data.get('logo')))
            self._setCombo(self._logoCorner, data.get('logoCorner', 'bottom-right'))
            stamp = P.getBool(props, 'scene.stamp')
            self._stampCase.setChecked(stamp and P.getBool(props, 'scene.stamp.case', True))
            self._stampTime.setChecked(stamp and P.getBool(props, 'scene.stamp.time', True))
            self._setCombo(self._stampCorner, props.get('scene.stamp.corner', 'bottom-left'))
            self._mirror.setChecked(P.getBool(props, 'repeats.mirror'))
            self._setVector(self._mirrorOrigin, P.getFloats(props, 'repeats.mirrorOrigin', (0, 0, 0)))
            self._setVector(self._mirrorNormal, P.getFloats(props, 'repeats.mirrorNormal', (0, 1, 0)))
            count = P.getInt(props, 'repeats.count', 0)
            self._periodic.setChecked(count > 0)
            if count > 0:
                self._copies.setValue(count)
            self._axisButtons[st.axisName(P.getFloats(props, 'repeats.axis', (0, 0, 1)))].setChecked(True)
            self._angle.setValue(P.getFloat(props, 'repeats.angle', 60.0))
            layout = props.get('viewports.layout', '1')
            self._layoutButtons.get(layout, self._layoutButtons['1']).setChecked(True)
            self._link.setChecked(P.getBool(props, 'viewports.linked', True))
            self._camDuration.setValue(P.getFloat(props, 'camera.duration', 4.0))
            self._camFps.setValue(int(round(P.getFloat(props, 'camera.fps', 24.0))))
            self._orbitFrames.setValue(st.orbitFramesOf(graphic))
            self._rebuildKeyViews(graphic)
            controller = self._controller(view, create=False)
            if controller is not None:
                self._tfps.setValue(int(round(controller.fps())))
                self._tloop.setChecked(bool(controller.isLoop()))
                self._tfollow.setChecked(bool(controller.isFollowLatest()))
        except Exception:
            logger.debug('scenes page: scene tools not synced', exc_info=True)
        finally:
            self._syncing = False
        self._updateToolVisibility()

    @staticmethod
    def _setCombo(combo, data):
        index = combo.findData(data)
        if index >= 0:
            combo.setCurrentIndex(index)

    # Views and camera
    def _setParallel(self, on):
        view = self._view()
        if view is None:
            return
        if getattr(view, '_graphic', None) is not None or not hasattr(view, '_sceneManager'):
            self._fire(view, '_setParallel', bool(on))
            return
        view._sceneManager.setParallelProjection(bool(on))
        view._view.refresh()

    def _saveView(self):
        self._viaView('_saveNamedView')
        self.refresh()
        self._rebuildKeyViews(getattr(self._quietView(), '_graphic', None))

    def restoreViewMenu(self) -> QMenu:
        """'Restore ▾': one entry per saved camera (named views, scenes)."""
        menu = QMenu(self)
        menu.setObjectName('results.scenes.tool.restoreView.menu')
        from foamflow.view.results.graphics import scene_tools as st
        for name, camera in self._namedViews().items():
            menu.addAction(name, lambda c=camera: self._applyCamera(c))
        for scene in loadScenes():
            camera, _look = st.splitSceneCamera(scene.cameraJson)
            if camera:
                menu.addAction(scene.name, lambda c=camera: self._applyCamera(c))
        if menu.isEmpty():
            action = menu.addAction(self.tr('No saved views'))
            action.setEnabled(False)
        return menu

    def _restoreMenu(self):
        menu = self.restoreViewMenu()
        button = self._toolButtons['restoreView']
        menu.popup(button.mapToGlobal(button.rect().bottomLeft()))

    def _mouse(self, which):
        view = self._view()
        if view is None:
            return
        from foamflow.view.results.graphics import interactor_styles
        self._fire(view, '_setMouseMapping', getattr(interactor_styles, which))
        self._mouseInfo.setText(self.tr('Standard mouse buttons') if which == 'FLUENT'
                                else self.tr('Left drag rotates, Shift pans, Ctrl dollies'))

    # Lights
    def _lightsChanged(self):
        from foamflow.view.results.graphics import scene_tools as st
        view = self._quietView()
        if view is None:
            return
        head, amb = self._headlight.value() * 0.05, self._ambient.value() * 0.05
        st.setLights(view, head, amb, persist=False)
        self._later('lights', lambda: st.setLights(self._quietView(), head, amb, persist=True))

    # Background
    def _setBackgroundStyle(self, preset):
        from foamflow.view.results.graphics import scene_tools as st
        view = self._view()
        if view is not None:
            st.setBackgroundStyle(view, preset)
        self._updateToolVisibility()

    def _paintSwatches(self):
        for button, colour in zip((self._bg1, self._bg2), self._bgColourValues):
            hexColour = '#%02x%02x%02x' % tuple(int(round(max(0.0, min(1.0, c)) * 255)) for c in colour)
            button.showColor(QColor(hexColour))     # repainting is not a pick

    def setBackgroundColours(self, color1, color2):
        from foamflow.view.results.graphics import scene_tools as st
        self._bgColourValues = [tuple(color1), tuple(color2)]
        self._paintSwatches()
        view = self._view()
        if view is not None:
            st.setBackgroundColours(view, color1, color2)

    def _backgroundPicked(self, index, colour):
        values = list(self._bgColourValues)
        values[index] = (colour.redF(), colour.greenF(), colour.blueF())
        self.setBackgroundColours(*values)

    # Annotations
    def _annotationPayload(self) -> dict:
        from foamflow.view.results.graphics import scene_tools as st
        view = self._quietView()
        graphic = getattr(view, '_graphic', None)
        data = st.annotationData(graphic) if graphic is not None else {}
        from .scene_notes import noteTexts
        data['texts'] = noteTexts(self, self._annText.toPlainText())     # RG-106: the rows of the notes form
        data['ruler'] = self._ruler.isChecked()
        data['logoFile'] = self._logoPath
        data['logo'] = self._logoPath if self._logo.isChecked() else ''
        data['logoCorner'] = self._logoCorner.currentData()
        from .scene_callouts import writePayload   # P4 SCN-12
        return writePayload(self, data)

    def applyAnnotationText(self):
        self._writeAnnotations()

    def _writeAnnotations(self):
        from foamflow.view.results.graphics import scene_tools as st
        self._updateToolVisibility()
        if self._syncing:
            return
        view = self._quietView()
        if getattr(view, '_graphic', None) is None:
            return
        data = self._annotationPayload()
        self._annItems = list(data['texts'])
        st.setAnnotationData(view, data)

    def _chooseLogo(self):
        fileName, _ = QFileDialog.getOpenFileName(
            self, self.tr('Logo image'), self._logoPath,
            self.tr('Images (*.png *.jpg *.jpeg *.bmp *.tif *.tiff)'))
        if fileName:
            self._logoPath = fileName
            self._writeAnnotations()

    def _writeStamp(self):
        from foamflow.view.results.graphics import scene_tools as st
        view = self._quietView()
        if self._syncing or getattr(view, '_graphic', None) is None:
            return
        st.setStamp(view, self._stampCase.isChecked(), self._stampTime.isChecked(),
                    self._stampCorner.currentData())

    # Mirror and periodic repeats
    def _repeatsLater(self):
        if not self._syncing:
            self._later('repeats', self._writeRepeats)

    def _writeRepeats(self):
        from foamflow.view.results.graphics import scene_tools as st
        self._updateToolVisibility()
        view = self._quietView()
        if self._syncing or getattr(view, '_graphic', None) is None:
            return
        axis = next((k for k, b in self._axisButtons.items() if b.isChecked()), 'Z')
        st.setRepeats(view, self._mirror.isChecked(), self._vectorValue(self._mirrorOrigin),
                      self._vectorValue(self._mirrorNormal), self._periodic.isChecked(),
                      self._copies.value(), axis, self._angle.value())

    # Viewports
    def _writeViewports(self):
        from foamflow.view.results.graphics import scene_tools as st
        view = self._quietView()
        if self._syncing or getattr(view, '_graphic', None) is None:
            return
        layout = next((k for k, b in self._layoutButtons.items() if b.isChecked()), '1')
        st.setViewports(view, layout, self._link.isChecked())

    # Camera animation
    def _rebuildKeyViews(self, graphic):
        checked = {n for n, b in self._keyViewBoxes.items() if b.isChecked()}
        self._clear(self._keyViewsLayout)
        self._keyViewBoxes = {}
        named = list(loadNamedViews(getattr(graphic, 'renderOptions', None)))
        try:
            stored = [n for n, _c in json.loads(
                (getattr(graphic, 'renderOptions', None) or {}).get('camera.keyViews', '[]'))]
        except (ValueError, TypeError):
            stored = []
        if stored:
            checked = set(stored)
        for name in ['+X', '+Y', '+Z', 'ISO'] + [n for n in named if n not in ('+X', '+Y', '+Z', 'ISO')]:
            box = QCheckBox(name)
            box.setObjectName(f'results.scenes.tool.cav.{name}')
            box.setChecked(name in checked if checked else name in ('+X', 'ISO'))
            self._keyViewsLayout.addWidget(box)
            self._keyViewBoxes[name] = box
        self._keyViewsLayout.addStretch(1)

    def keyViews(self) -> list:
        """[(name, camera)] of the ticked key views, in the row's order."""
        from foamflow.view.results.graphics import scene_tools as st
        view = self._quietView()
        sceneManager = getattr(view, '_sceneManager', None)
        if sceneManager is None:
            return []
        names = [n for n, b in self._keyViewBoxes.items() if b.isChecked()]
        return st.resolveKeyViews(sceneManager, names, self._namedViews())

    def _needTwoViews(self, keyViews) -> bool:
        if len(keyViews) >= 2:
            return True
        QMessageBox.information(self, self.tr('Camera animation'),
                                self.tr('Tick at least two key views.'))
        return False

    def previewCameraPath(self):
        """▶ Preview: fly the camera through the key views, one frame per tick."""
        from foamflow.view.results.graphics import scene_tools as st
        view = self._view()
        keyViews = self.keyViews() if view is not None else []
        if view is None or not self._needTwoViews(keyViews):
            return None
        frames = st.cameraPathFrames(st._sceneRenderer(view), keyViews,
                                     self._camDuration.value(), self._camFps.value())
        timer = QTimer(self)
        timer.setInterval(max(1, int(1000 / max(1, self._camFps.value()))))

        def step():
            try:
                next(frames)
                view._view.refresh()
            except StopIteration:
                timer.stop()
                timer.deleteLater()
                self._cameraPreview = None
        timer.timeout.connect(step)
        if self._cameraPreview is not None:
            self._cameraPreview.stop()
        self._cameraPreview = timer
        timer.start()
        return frames

    def saveCameraAnimation(self):
        """Save as animation: the path is stored where the camera animation
        reads it (renderOptions), and a Camera path recipe is added on the
        Animations page."""
        from foamflow.view.results.graphics import scene_tools as st
        view = self._view()
        graphic = getattr(view, '_graphic', None)
        keyViews = self.keyViews() if graphic is not None else []
        if graphic is None or not self._needTwoViews(keyViews):
            return None
        st.storeCameraPath(graphic, keyViews, self._camDuration.value(), self._camFps.value())
        page = None
        try:
            self._workspace.setActiveCategory(ResultsCategory.ANIMATIONS)
            page = self._workspace.shownPage()
        except Exception:
            logger.debug('scenes page: animations page not reachable', exc_info=True)
        if page is not None and hasattr(page, 'newRecipe'):
            return page.newRecipe('camera')
        return True

    # Time toolbar
    def _controller(self, view=None, create=True):
        view = view if view is not None else self._quietView()
        if view is None or getattr(view, '_graphic', None) is None and not create:
            return getattr(view, '_timeController', None) if view is not None else None
        get = getattr(view, 'timeController', None)
        try:
            return get() if callable(get) else None
        except Exception:
            return None

    def _controllerCall(self, name, *args):
        if self._syncing:
            return
        controller = self._controller()
        if controller is not None:
            getattr(controller, name)(*args)

    def _timeToolbarClick(self, buttonName):
        """Record / Camera trigger the time toolbar's own buttons (I-03)."""
        view = self._view()
        if view is None or not self._fire(view, 'openTimeToolbar'):
            return
        toolbar = getattr(view, '_timeToolbar', None)
        button = getattr(toolbar, buttonName, None)
        if button is not None:
            button.click()

    @staticmethod
    def _spawn(coro):
        import asyncio
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None
        if loop is not None:
            return loop.create_task(coro)
        try:
            return asyncio.ensure_future(coro)
        except RuntimeError:
            return asyncio.run(coro)

    def _saveOrbitFrames(self, frames: int) -> None:
        """Frames per turn, kept on the graphic so the time toolbar's Orbit
        uses it too."""
        from foamflow.view.results.graphics import scene_tools as st
        graphic = getattr(self._view(), '_graphic', None)
        if graphic is None:
            return
        graphic.renderOptions['camera.orbitFrames'] = str(int(frames))  # == st.ORBIT_FRAMES_KEY; a literal names the leaf
        from foamflow.commands.results_graphics import client as _gc   # results.graphic_edit.save
        _gc.save(graphic)

    def runOrbit(self):
        from foamflow.view.results.graphics import scene_tools as st
        view = self._view()
        if view is not None:
            return self._spawn(st.runOrbit(view, self._orbitFrames.value()))
        return None

    def runSweep(self):
        from foamflow.view.results.graphics import scene_tools as st
        view = self._view()
        if view is None:
            return None
        if not st.planeClipControls(view):
            QMessageBox.information(self, self.tr('Sweep'), self.tr(
                'Add a plane clip to a graphic (Display tab) to sweep it.'))
            return None
        return self._spawn(st.runSweep(view, self._sweepAxis.currentData(),
                                       self._sweepSteps.value()))

    # -- Screenshot ----------------------------------------------------- #
    def _buildShot(self) -> QWidget:
        from foamflow.view.results.graphics import scene_tools
        root = QWidget()
        outer = QVBoxLayout(root)
        box = QGroupBox(self.tr('Screenshot of the current view'))
        box.setObjectName('results.shot.group')
        form = QFormLayout(box)
        self._shotForm = form
        self._shotFormat = QComboBox()
        self._shotFormat.setObjectName('results.shot.format')
        try:
            self._shotSpecs = scene_tools._inventory().imageExportFormats()
        except Exception:
            self._shotSpecs = []
        for spec in self._shotSpecs:
            self._shotFormat.addItem(spec.label, spec.suffix)
        self._shotFormat.currentIndexChanged.connect(self._shotFormatChanged)
        form.addRow(self.tr('Format'), self._shotFormat)
        self._shotScale = QSpinBox(minimum=1, maximum=8)
        self._shotScale.setObjectName('results.shot.scale')
        self._shotScale.setPrefix('×')
        self._shotScale.setValue(1)
        self._shotScale.valueChanged.connect(self._updateShotFile)
        form.addRow(self.tr('Size'), self._shotScale)
        self._shotQuality = QSpinBox(minimum=50, maximum=100)
        self._shotQuality.setObjectName('results.shot.quality')
        self._shotQuality.setValue(95)
        form.addRow(self.tr('JPEG quality'), self._shotQuality)
        self._shotDpi = QSpinBox(minimum=72, maximum=2400)
        self._shotDpi.setObjectName('results.shot.dpi')
        self._shotDpi.setSingleStep(50)
        self._shotDpi.setValue(300)
        self._shotDpi.valueChanged.connect(self._updateShotFile)
        form.addRow(self.tr('DPI'), self._shotDpi)
        self._shotSamples = QSpinBox(minimum=0, maximum=64)
        self._shotSamples.setObjectName('results.shot.samples')
        self._shotSamples.setValue(8)
        self._shotSamples.setSpecialValueText(self.tr('Off'))
        form.addRow(self.tr('Anti-aliasing'), self._shotSamples)
        self._shotTransparent = WrapCheckBox(self.tr('Transparent (PNG, TIFF)'))
        self._shotTransparent.setObjectName('results.shot.transparent')
        self._shotWhite = WrapCheckBox(self.tr('White paper'))
        self._shotWhite.setObjectName('results.shot.whitePaper')
        form.addRow(self.tr('Background'), wrapRow([self._shotTransparent, self._shotWhite], spacing=8))
        self._shotLegend = WrapCheckBox(self.tr('Legend'))
        self._shotLegend.setObjectName('results.shot.legend')
        self._shotLegend.setChecked(True)
        self._shotAnnotations = WrapCheckBox(self.tr('Annotations'))
        self._shotAnnotations.setObjectName('results.shot.annotations')
        self._shotAnnotations.setChecked(True)
        form.addRow(self.tr('Include'), wrapRow([self._shotLegend, self._shotAnnotations], spacing=8))
        self._shotFolder = ElidedPathEdit()
        self._shotFolder.setObjectName('results.shot.folder')
        self._shotFolder.setText(self._defaultShotFolder())
        self._shotFolder.textChanged.connect(self._updateShotFile)
        form.addRow(pathBlock(self.tr('Folder'), self._shotFolder,
                              self._button('results.shot.browse', self.tr('…'), self._browseShot)))
        self._shotFile = QLabel('')
        self._shotFile.setObjectName('results.shot.file')
        self._shotFile.setProperty('muted', True)
        self._shotFile.setWordWrap(True)
        form.addRow(self.tr('File'), self._shotFile)
        form.addRow(wrapRow([
            self._button('results.shot.save', self.tr('📷 Save screenshot'), self.saveShot),
            self._button('results.shot.copy', self.tr('Copy to clipboard'), self.copyShot)]))
        outer.addWidget(box)
        outer.addStretch(1)
        self._shotFormatChanged()
        from . import scene_export3d, scene_montage   # P4 SCN-15 / SCN-14
        scene_montage.install(self, outer)
        scene_export3d.install(self, outer)
        from . import scene_macros   # P4 SCN-16
        scene_macros.install(self, outer)
        return root

    def _compactShot(self) -> None:
        """Screenshot tab: tighter rows so it fits a 1080 px screen without a scroll bar."""
        root = self._tabs.widget(TABS.index('shot')).widget()
        root.layout().setSpacing(4)
        root.layout().setContentsMargins(0, 0, 0, 0)
        for form in root.findChildren(QFormLayout):
            form.setVerticalSpacing(3)

    def _defaultShotFolder(self) -> str:
        try:
            from foamflow.base.render.exporters import defaultMediaDir
            from foamflow.services.results import result_files
            mediaDir = defaultMediaDir(result_files.case_root())
            return str(mediaDir) if mediaDir else ''
        except Exception:
            return ''

    def _shotSuffix(self) -> str:
        return self._shotFormat.currentData() or '.png'

    def _shotFormatChanged(self, _index=0):
        self._shotForm.setRowVisible(
            self._shotQuality, self._shotSuffix().lower() in ('.jpg', '.jpeg'))
        self._updateShotFile()

    def _baseSize(self) -> tuple:
        try:
            view = self._workspace._viewport.currentView()
            return tuple(view._view.renderer().GetRenderWindow().GetSize())
        except Exception:
            return (0, 0)

    def shotPath(self) -> Optional[Path]:
        from foamflow.view.results.graphics import scene_tools as st
        folder = self._shotFolder.text().strip()
        return st.nextScreenshotPath(folder, self._shotSuffix()) if folder else None

    def _updateShotFile(self, _value=0):
        path = self.shotPath()
        if path is None:
            self._shotFile.setText(self.tr('Choose a folder'))
            return
        width, height = self._baseSize()
        scale, dpi = self._shotScale.value(), self._shotDpi.value()
        if width and height:
            self._shotFile.setText(self.tr('{0} · {1} × {2} px · {3:.1f} cm wide at {4} DPI').format(
                path.as_posix(), width * scale, height * scale, width * scale / dpi * 2.54, dpi))
        else:
            self._shotFile.setText(self.tr('{0} · the view’s size ×{1}').format(
                path.as_posix(), scale))

    def _browseShot(self):
        folder = QFileDialog.getExistingDirectory(
            self, self.tr('Screenshot folder'), self._shotFolder.text())
        if folder:
            self._shotFolder.setText(folder)

    def shotOptions(self) -> dict:
        """Same mapping ScreenshotDialog.options() returns."""
        return {
            'path': self.shotPath(),
            'scale': self._shotScale.value(),
            'transparent': self._shotTransparent.isChecked(),
            'whitePaper': self._shotWhite.isChecked(),
            'quality': self._shotQuality.value(),
            'dpi': self._shotDpi.value(),
            'samples': self._shotSamples.value(),
            'includeLegend': self._shotLegend.isChecked(),
            'includeAnnotations': self._shotAnnotations.isChecked(),
        }

    def saveShot(self):
        """Save with the inline options through the same path the
        ScreenshotDialog flow ends in (`scene_tools.captureWithOptions`)."""
        view = self._view()
        if view is None:
            return None
        options = self.shotOptions()
        if options['path'] is None:
            return None
        options['path'].parent.mkdir(parents=True, exist_ok=True)
        from foamflow.view.results.graphics import scene_tools
        saved = scene_tools.captureWithOptions(
            self, view._view.renderer().GetRenderWindow(), view._sceneManager,
            view._view.refresh, options)
        self._updateShotFile()
        return saved

    def copyShot(self) -> bool:
        """Copy to clipboard with the same options (no file is written)."""
        view = self._view()
        if view is None:
            return False
        from foamflow.view.results.graphics import scene_tools
        return scene_tools.copyWithOptions(
            self, view._view.renderer().GetRenderWindow(), view._sceneManager,
            view._view.refresh, self.shotOptions())


# ---------------------------------------------------------------------- #
# Registration (WP-20 page registry)
# ---------------------------------------------------------------------- #
def _factory(workspace) -> QWidget:
    return ScenesPage(workspace)


def registerPages(registry) -> None:
    # MenuItem lives in a non-results view package; resolved by name so the
    # facade guard (test_gfx_w3b_facade_guard) sees no view-to-view import.
    from foamflow.view.main_window.navigator_view import MenuItem as menuItem
    registry.register(menuItem.MENU_RESULTS_SCENES, _factory)


# WP-G: widgets of the inline Scene tools (kept below the cited lines).
from PySide6.QtCore import QTimer  # noqa: E402
from PySide6.QtWidgets import (  # noqa: E402
    QButtonGroup, QDoubleSpinBox, QMenu, QMessageBox,
    QPlainTextEdit,
)

# Narrow-sheet widgets for the Scene tools rows (imported last so the
# cited lines keep their numbers).
from foamflow.view.widgets.narrow_widgets import (  # noqa: E402
    WrapCheckBox, WrapRowLayout, fitFormsAndCombos)


def applySceneToWorkspace(workspace, scene) -> list:
    """AH RX P1-11: ``ScenesPage.applyScene`` without a page, for the Images
    batch export: graphics and opacity through the workspace's ``_openScene``
    (or the camera alone for a camera-only scene), then the saved look."""
    from foamflow.view.results.graphics import scene_tools as st
    camera, look = st.splitSceneCamera(scene.cameraJson)
    viewport = getattr(workspace, '_viewport', None)
    if scene.members:
        opener = getattr(workspace, '_openScene', None)
        if opener is None:
            raise RuntimeError('this view cannot open a saved scene')
        workspace._sceneForPicture = True      # the saved eyes stay as they are
        try:
            opener(scene)
        finally:
            workspace._sceneForPicture = False
    elif camera and viewport is not None:
        viewport.restoreCamera(camera)
    if not look or viewport is None:
        return []
    return st.applyLook(viewport.currentView(), look)


# ---------------------------------------------------------------------- #
# S6-4 part 4b: the open Scenes page as the window part ``results_scenes``
# (operations results.scenes.*). Methods take and return plain values; a
# message box the page would show becomes the operation's refusal.
# ---------------------------------------------------------------------- #
from foamflow.commands.results_graphics import client as _gclient  # noqa: E402


class _Boxes:
    """While a provider call runs: QMessageBox.warning / information /
    critical record their text instead of showing a window."""

    NAMES = ('warning', 'information', 'critical')

    def __enter__(self):
        self.shown = []
        self._saved = {n: QMessageBox.__dict__.get(n) for n in self.NAMES}

        def make(kind):
            def box(_parent, title, text, *a, **k):
                self.shown.append((kind, str(title), str(text)))
                return QMessageBox.StandardButton.Ok
            return staticmethod(box)
        for n in self.NAMES:
            setattr(QMessageBox, n, make(n))
        return self

    def __exit__(self, *exc):
        for n, original in self._saved.items():
            if original is None:
                try:
                    delattr(QMessageBox, n)
                except AttributeError:
                    pass
            else:
                setattr(QMessageBox, n, original)
        return False

    def refuse(self, reason='refused'):
        """The first text shown, as the operation's refusal."""
        if not self.shown:
            return
        from foamflow.commands.errors import ExecutionFailed
        _kind, title, text = self.shown[0]
        raise ExecutionFailed(text, reason=reason, title=title)


class ScenesPageProvider:
    """The open ``ScenesPage`` widgets, by plain values."""

    @staticmethod
    def pages() -> list:
        from PySide6.QtWidgets import QApplication
        qapp = QApplication.instance()
        if qapp is None:
            return []
        out = []
        for widget in qapp.allWidgets():
            try:
                if isinstance(widget, ScenesPage):
                    out.append(widget)
            except RuntimeError:        # a widget being deleted
                continue
        return out

    def page(self) -> ScenesPage:
        from foamflow.commands.errors import PreconditionFailed
        pages = self.pages()
        if not pages:
            raise PreconditionFailed('no Scenes page is open', reason='no_scenes_page')
        shown = [p for p in pages if p.isVisible()]
        return (shown or pages)[0]

    @staticmethod
    def _viewOf(page):
        from foamflow.commands.errors import PreconditionFailed
        view = page._quietView()
        if view is None:
            raise PreconditionFailed('no graphic view is shown', reason='no_view')
        return view

    @staticmethod
    def _folder(page, folder=None) -> str:
        from foamflow.commands.errors import PreconditionFailed
        if folder is not None:
            page._shotFolder.setText(folder)
        text = page._shotFolder.text().strip()
        if not text:
            raise PreconditionFailed('choose a screenshot folder first', reason='no_folder')
        return text

    # -- results.scenes.state
    def state(self) -> dict:
        from . import scene_macros
        page = self.page()
        rec = page._macroRecorder
        store = scene_macros.storePath(page)
        return {
            'tab': page.currentTab(),
            'entries': [{'kind': entry[0], 'key': entry[1], 'name': entry[2]} for entry in page.entries()],
            'key_views': {n: bool(b.isChecked()) for n, b in page._keyViewBoxes.items()},
            'camera_path': {'duration': float(page._camDuration.value()), 'fps': int(page._camFps.value())},
            'sweep': {'axis': page._sweepAxis.currentData(), 'steps': int(page._sweepSteps.value())},
            'shot': {'folder': page._shotFolder.text(), 'format': page._shotSuffix(),
                     'formats': [s.suffix for s in page._shotSpecs],
                     'scale': page._shotScale.value(), 'quality': page._shotQuality.value(),
                     'dpi': page._shotDpi.value(), 'samples': page._shotSamples.value(),
                     'transparent': page._shotTransparent.isChecked(), 'white_paper': page._shotWhite.isChecked(),
                     'legend': page._shotLegend.isChecked(), 'annotations': page._shotAnnotations.isChecked()},
            'montage': {'tiles': len(page._montageTiles), 'columns': page._montageColumns.value(),
                        'captions': page._montageCaptions.isChecked()},
            'export3d': {'format': page._export3dFormat.currentData()},
            'macros': [m['name'] for m in page._macros],
            'recording': bool(rec.isRecording()),
            'recorded_steps': len(rec.steps) if rec.isRecording() else 0,
            'macro_file': None if store is None else str(store),
        }

    # -- results.scenes.tab_select
    def selectTab(self, tab) -> dict:
        page = self.page()
        page.showTab(tab)
        return {'tab': page.currentTab()}

    # -- results.scenes.scene_save
    def saveScene(self, name) -> dict:
        from foamflow.commands import session
        from foamflow.commands.errors import ExecutionFailed
        from foamflow.commands.results_graphics.scenes import scene_dict
        from foamflow.view.results.not_saved import notSavedText
        page = self.page()
        self._viewOf(page)
        before = {s.uuid for s in loadScenes()}
        session().call('workspace.scene.save', {'name': name}, raw=True)
        added, failed = [], None
        for scene in loadScenes():
            if scene.uuid in before:
                continue
            try:
                page._captureInto(scene)
                _gclient.scene_update(scene)
                page._storeSceneThumb(scene)
                added.append(scene)
            except Exception as exc:    # noqa: BLE001 - the page's own "Not saved" path
                logger.exception('scenes page: new scene not completed')
                failed = exc
        page.refresh()
        if failed is not None:
            raise ExecutionFailed(notSavedText(failed), cause=failed, reason='not_completed')
        return scene_dict(added[0]) if added else {}

    # -- results.scenes.camera_path
    def cameraPath(self, mode, views=None, duration=None, fps=None) -> dict:
        from foamflow.commands.errors import NotFound, PreconditionFailed
        page = self.page()
        view = self._viewOf(page)
        if not page._keyViewBoxes:
            page._rebuildKeyViews(getattr(view, '_graphic', None))
        if views is not None:
            unknown = [v for v in views if v not in page._keyViewBoxes]
            if unknown:
                raise NotFound(f'no key view {unknown[0]}', field='views', reason='unknown_view', id=unknown[0])
            for n, box in page._keyViewBoxes.items():
                box.setChecked(n in views)
        if duration is not None:
            page._camDuration.setValue(float(duration))
        if fps is not None:
            page._camFps.setValue(int(fps))
        names = [n for n, b in page._keyViewBoxes.items() if b.isChecked()]
        if len(page.keyViews()) < 2:
            raise PreconditionFailed('Tick at least two key views.', reason='too_few_views')
        with _Boxes() as boxes:
            out = page.previewCameraPath() if mode == 'preview' else page.saveCameraAnimation()
        boxes.refuse()
        result = {'mode': mode, 'views': names, 'duration': float(page._camDuration.value()),
                  'fps': int(page._camFps.value())}
        if mode == 'preview':
            result['started'] = out is not None
        else:
            result['recipe'] = out is not None and out is not True
        return result

    # -- results.scenes.sweep
    def sweep(self, axis='X', steps=60) -> dict:
        from foamflow.commands.errors import PreconditionFailed
        from foamflow.view.results.graphics import scene_tools as st
        page = self.page()
        view = self._viewOf(page)
        page._sweepAxis.setCurrentIndex(page._sweepAxis.findData(axis))
        page._sweepSteps.setValue(int(steps))
        if not st.planeClipControls(view):
            raise PreconditionFailed('Add a plane clip to a graphic (Display tab) to sweep it.',
                                     reason='no_plane_clip')
        with _Boxes() as boxes:
            task = page.runSweep()
        boxes.refuse()
        return {'axis': axis, 'steps': int(steps), 'started': task is not None}

    # -- results.scenes.shot
    def shot(self, action, folder=None, format=None, scale=None, quality=None, dpi=None, samples=None,
             transparent=None, white_paper=None, legend=None, annotations=None) -> dict:
        from foamflow.commands.errors import FieldError, ValidationFailed
        page = self.page()
        if format is not None:
            index = page._shotFormat.findData(format)
            if index < 0:
                text = f'format is one of {[s.suffix for s in page._shotSpecs]}'
                raise ValidationFailed(text, errors=[FieldError('format', 'not_a_choice', text, reason='invalid_choice')])
            page._shotFormat.setCurrentIndex(index)
        for widget, value in ((page._shotScale, scale), (page._shotQuality, quality), (page._shotDpi, dpi),
                              (page._shotSamples, samples)):
            if value is not None:
                widget.setValue(int(value))
        for widget, value in ((page._shotTransparent, transparent), (page._shotWhite, white_paper),
                              (page._shotLegend, legend), (page._shotAnnotations, annotations)):
            if value is not None:
                widget.setChecked(bool(value))
        if action == 'save':
            self._folder(page, folder)
        elif folder is not None:
            page._shotFolder.setText(folder)
        self._viewOf(page)
        options = {k: (str(v) if isinstance(v, Path) else v) for k, v in page.shotOptions().items()}
        with _Boxes() as boxes:
            done = page.saveShot() if action == 'save' else page.copyShot()
        boxes.refuse('not_written' if action == 'save' else 'not_copied')
        if action == 'save':
            return {'action': action, 'path': None if done is None else str(done), 'options': options}
        return {'action': action, 'copied': bool(done), 'options': options}

    # -- results.scenes.montage
    def montage(self, action, columns=None, captions=None) -> dict:
        from foamflow.commands.errors import ExecutionFailed, PreconditionFailed
        from . import scene_montage
        page = self.page()
        if columns is not None:
            page._montageColumns.setValue(int(columns))
        if captions is not None:
            page._montageCaptions.setChecked(bool(captions))
        path = None
        if action == 'add':
            self._viewOf(page)
            if not scene_montage.addCurrentView(page):
                raise ExecutionFailed('the view could not be grabbed', reason='not_grabbed')
        elif action == 'clear':
            scene_montage.clearTiles(page)
        else:
            if not page._montageTiles:
                raise PreconditionFailed('add a view first', reason='no_tiles')
            self._folder(page)
            with _Boxes() as boxes:
                path = scene_montage.saveMontage(page)
            boxes.refuse('not_written')
        out = {'action': action, 'tiles': len(page._montageTiles)}
        if action == 'save':
            out['path'] = None if path is None else str(path)
        return out

    # -- results.scenes.export3d
    def export3d(self, format, folder=None) -> dict:
        from . import scene_export3d
        page = self.page()
        page._export3dFormat.setCurrentIndex(page._export3dFormat.findData(format))
        self._folder(page, folder)
        self._viewOf(page)
        with _Boxes() as boxes:
            written = scene_export3d.exportFromPage(page)
        boxes.refuse('not_written')
        return {'format': format, 'path': None if written is None else str(written)}

    # -- results.scenes.macro_record
    def macroRecord(self, on, name=None) -> dict:
        from foamflow.commands.errors import PreconditionFailed
        from . import scene_macros
        page = self.page()
        rec = page._macroRecorder
        if on:
            if not rec.isRecording():
                scene_macros.toggleRecord(page)
            return {'recording': True, 'steps': len(rec.steps), 'saved': None}
        if not rec.isRecording():
            raise PreconditionFailed('no macro is being recorded', reason='not_recording')
        steps = len(rec.steps)
        answer = (name or '').strip()
        willSave = bool(steps and scene_macros.storePath(page) and answer)
        asked = scene_macros._askName
        scene_macros._askName = lambda _page, _default: answer    # the name prompt's answer
        try:
            with _Boxes() as boxes:
                scene_macros.toggleRecord(page)
        finally:
            scene_macros._askName = asked
        boxes.refuse('not_written')
        return {'recording': False, 'steps': steps, 'saved': answer if willSave else None}

    @staticmethod
    def _macro(page, name):
        from foamflow.commands.errors import NotFound, PreconditionFailed
        if page._macroRecorder.isRecording():
            raise PreconditionFailed('stop recording first', reason='recording')
        index = page._macroList.findText(name)
        if index < 0 or not any(m['name'] == name for m in page._macros):
            raise NotFound(f'no macro {name}', field='name', reason='unknown_macro', id=name)
        page._macroList.setCurrentIndex(index)

    # -- results.scenes.macro_play
    def macroPlay(self, name) -> dict:
        from . import scene_macros
        page = self.page()
        self._macro(page, name)
        done = scene_macros.playSelected(page)
        return {'played': len(done), 'skipped': sum(isinstance(r, Exception) for _op, r in done),
                'steps': [op for op, _r in done]}

    # -- results.scenes.macro_delete
    def macroDelete(self, name) -> dict:
        from foamflow.commands.errors import PreconditionFailed
        from . import scene_macros
        page = self.page()
        self._macro(page, name)
        if scene_macros.storePath(page) is None:
            raise PreconditionFailed('choose a screenshot folder first', reason='no_folder')
        scene_macros.deleteSelected(page)
        return {'deleted': name, 'macros': [m['name'] for m in page._macros]}


_SCENES_PAGES = ScenesPageProvider()


def _attachScenesPages():
    from foamflow.commands.shell import host as _host
    _host.attach('results_scenes', _SCENES_PAGES)


_attachScenesPages()


# FF-0426 (D-WIRE, D-DC-R9): with no saved camera the Restore menu shows one
# disabled entry, "No saved views", which had no route: the state was visible
# only as a dead menu entry. The entry stays as the menu's state text (owner
# 2026-11-18: kept). The list the menu offers is now one helper
# (ScenesPage.restoreEntries) read by the menu and by results.scenes.state
# ('restore': the entries, and nothing_saved with the placeholder text), so a
# caller reads "nothing to restore" from the operation.
NO_SAVED_VIEWS = 'No saved views'


def _restoreEntries(self) -> list:
    """[(name, camera)] the Restore menu offers: the named views, then the scenes' cameras."""
    from foamflow.view.results.graphics import scene_tools as st
    out = list(self._namedViews().items())
    for scene in loadScenes():
        camera, _look = st.splitSceneCamera(scene.cameraJson)
        if camera:
            out.append((scene.name, camera))
    return out


def _restoreViewMenuFF0426(self) -> QMenu:
    """'Restore ▾': one entry per saved camera (named views, scenes)."""
    menu = QMenu(self)
    menu.setObjectName('results.scenes.tool.restoreView.menu')
    for name, camera in self.restoreEntries():
        menu.addAction(name, lambda c=camera: self._applyCamera(c))
    if menu.isEmpty():
        action = menu.addAction(self.tr(NO_SAVED_VIEWS))
        action.setEnabled(False)
    return menu


ScenesPage.restoreEntries = _restoreEntries
_restoreViewMenuFF0426.__wrapped__ = ScenesPage.restoreViewMenu
ScenesPage.restoreViewMenu = _restoreViewMenuFF0426
_state_before_ff0426 = ScenesPageProvider.state


def _stateFF0426(self) -> dict:
    out = _state_before_ff0426(self)
    names = [name for name, _camera in self.page().restoreEntries()]
    out['restore'] = {'entries': names, 'nothing_saved': not names,
                      'placeholder': NO_SAVED_VIEWS if not names else None}
    return out


_stateFF0426.__wrapped__ = _state_before_ff0426
ScenesPageProvider.state = _stateFF0426


# ---------------------------------------------------------------------------
# Step 4 S4 (2026-11-20).  Appended: the lines above are register-cited (FF-H712).
#
# FF-0478: Save screenshot tells a folder that cannot be made or a file that
# cannot be written (as Compose views does) instead of raising OSError out of the
# slot; through results.scenes.shot the told warning is the not_written refusal.
_saveShotRaisingOSError = ScenesPage.saveShot


def _saveShotTellingOSError(self):
    try:
        return _saveShotRaisingOSError(self)
    except OSError as exc:
        logger.exception('scenes page: the screenshot was not written')
        QMessageBox.warning(self, self.tr('Save screenshot'),
                            self.tr('Could not save the screenshot:\n{0}').format(exc))
        return None


_saveShotTellingOSError.__name__ = 'saveShot'
_saveShotTellingOSError.__qualname__ = 'ScenesPage.saveShot'
_saveShotTellingOSError.__wrapped__ = _saveShotRaisingOSError
ScenesPage.saveShot = _saveShotTellingOSError


# FF-0483: the debounced lights write goes to the view the sliders were moved
# on, taken when the write is queued; a view switch inside the 350 ms no longer
# writes the lights onto the other view.
_lightsChangedResolvingViewLate = ScenesPage._lightsChanged


def _lightsChangedOnQueuedView(self):
    from foamflow.view.results.graphics import scene_tools as st
    view = self._quietView()
    if view is None:
        return
    head, amb = self._headlight.value() * 0.05, self._ambient.value() * 0.05
    st.setLights(view, head, amb, persist=False)
    self._later('lights', lambda: st.setLights(view, head, amb, persist=True))


_lightsChangedOnQueuedView.__name__ = '_lightsChanged'
_lightsChangedOnQueuedView.__qualname__ = 'ScenesPage._lightsChanged'
_lightsChangedOnQueuedView.__wrapped__ = _lightsChangedResolvingViewLate
ScenesPage._lightsChanged = _lightsChangedOnQueuedView
