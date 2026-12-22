#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""How the Results page shares the window (R11.26, plan section B).

* the side panel of a graphic: short facts and four buttons, while its options
  are on the options bar (``options_bar``); the object list gets the height;
* the editor windows (graphic, surface): beside the side panel, on the screen,
  one width, Save as the main button;
* the view's right-click entries that opened a second copy of a graphic's
  options open the one graphic editor on the matching tab.

``install`` puts these on the classes of ``results_workspace_page`` (its cited
lines stay where they are).
"""
from __future__ import annotations

import html
import logging

from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtWidgets import QApplication, QComboBox, QDialog, QPushButton, QWidget

logger = logging.getLogger(__name__)

EDITOR_W, EDITOR_H = 560, 640
EDGE = 12
_FREE_H = 16777215


# ---------------------------------------------------------------------- #
# windows beside the side panel (RG-58, RG-129)
# ---------------------------------------------------------------------- #
def placedRect(wanted: QRect, panel: QRect, screen: QRect) -> QRect:
    """``wanted`` as it is when it is on ``screen`` and clear of ``panel``; else beside the panel, on the
    screen, level with the panel's top. A screen too narrow for both keeps the window on the screen."""
    size = wanted.size().boundedTo(screen.adjusted(EDGE, EDGE, -EDGE, -EDGE).size())
    rect = QRect(wanted.topLeft(), size)
    if screen.contains(rect) and not rect.intersects(panel):
        return rect
    x = panel.right() + 1 + EDGE
    if x + size.width() > screen.right() - EDGE:
        left = panel.left() - EDGE - size.width()                  # the panel is on the right side
        x = left if left >= screen.left() + EDGE else screen.right() - EDGE - size.width()
    y = min(max(panel.top(), screen.top() + EDGE), screen.bottom() - EDGE - size.height())
    return QRect(QPoint(max(x, screen.left() + EDGE), max(y, screen.top() + EDGE)), size)


def _screenRoom(page):
    screen = (page.screen() if page.isVisible() else None) or QApplication.primaryScreen()
    return None if screen is None else screen.availableGeometry()


def placeBeside(dialog, page) -> None:
    """Move an editor window off the page's list (and back onto the screen). Its title row counts."""
    room = _screenRoom(page)
    if room is None:
        return
    panel = QRect(page.mapToGlobal(QPoint(0, 0)), page.size()) if page.isVisible() else QRect()
    frame, client = dialog.frameGeometry(), dialog.geometry()
    if panel.isNull():
        panel = QRect(room.topLeft(), panel.size())
    rect = placedRect(frame, panel, room)
    dialog.resize(rect.width() - (frame.width() - client.width()),
                  rect.height() - (frame.height() - client.height()))
    dialog.move(rect.topLeft())


class EditorWindow(QDialog):
    """Hosts an editor. Enter in a field takes the value typed there; it presses no button (it used to press the
    first button of the editor, "Advanced...")."""

    def keyPressEvent(self, event) -> None:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) \
                and not isinstance(self.focusWidget(), QPushButton):
            event.accept()
            return
        super().keyPressEvent(event)


def makeSaveTheMainButton(dialog) -> None:
    """The blue button of an editor window is Save (or OK), whatever stands first in it."""
    main = None
    for button in dialog.findChildren(QPushButton):
        name, text = button.objectName().lower(), button.text().replace('&', '')
        if main is None and (name.endswith(('.save', 'save')) or text in (dialog.tr('Save'), 'Save')):
            main = button
        button.setAutoDefault(False)
        button.setDefault(False)
    if main is not None:
        main.setAutoDefault(True)
        main.setDefault(True)


# ---------------------------------------------------------------------- #
# the one graphic editor (RG-71)
# ---------------------------------------------------------------------- #
#: right-click entry -> words of the tab that holds the same options
_TAB_WORDS = {'vectors': ('Glyph', 'Vector', 'Arrow'), 'pathlines': ('Integration', 'Seed'),
              'filters': ('Filter', 'Clip'), 'particles': ('Particle',), 'colour': ('Colour', 'Color'),
              'volume': ('Volume', 'Display')}


def openGraphicEditor(view, what: str) -> bool:
    """Open the graphic editor for the graphic of ``view`` at the options ``what``. False when there is no
    Results page to open it (a view on its own keeps its own window)."""
    graphic = getattr(view, '_graphic', None)
    page = _livePage() if graphic is not None else None
    if page is None or page._resolveGraphic(graphic.uuid) is not graphic:
        return False
    page._graphicEditor = None
    page._editGraphic(graphic.uuid)
    editor = page._graphicEditor
    if editor is None:                                 # the time question was answered with Cancel
        return True
    controls = getattr(view, '_selectedControls', None) or ()
    item = getattr(controls[0], 'displayItem', None) if len(controls) == 1 else None
    showEditorPart(editor, what, item)
    return True


def showEditorPart(editor, what: str, item=None) -> None:
    """The surface ``item`` and the tab with the options ``what``, on front."""
    combo = getattr(editor, '_itemCombo', None)
    if isinstance(combo, QComboBox) and item is not None:
        for i in range(combo.count()):
            if combo.itemData(i) is item:
                combo.setCurrentIndex(i)
                break
    tabs = editor._tabs
    for word in _TAB_WORDS.get(what, ()):
        for i in range(tabs.count()):
            if word.lower() in tabs.tabText(i).lower():
                tabs.setCurrentIndex(i)
                return


def installOnView(viewClass) -> None:
    """The right-click entries of the view open the graphic editor; a view without a Results page keeps its window."""
    for name, what in (('_openVectorsPanel', 'vectors'), ('_openPathlinesPanel', 'pathlines'),
                       ('_openFiltersPanel', 'filters'), ('_openParticlesPanel', 'particles'),
                       ('_openVolumeDialog', 'volume'), ('_colormapDoubleClicked', 'colour'),
                       ('_openDisplayItemDialog', 'volume')):
        _wrapOpener(viewClass, name, what)
    _wrapPicked(viewClass)


def _livePage():
    from .page_registry import isClassicShell
    if isClassicShell():
        return None
    from foamflow.commands.shell import host
    page = getattr(host.attached('workspace'), '_page', None)
    return page if hasattr(page, '_editGraphic') else None


def _wrapPicked(viewClass) -> None:
    own = viewClass._actorPicked

    def _actorPicked(self, actor, ctrlKeyPressed=False, forContextMenu=False):
        """A click on a graphic of the picture selects it in the list, so the options bar shows its options (B4)."""
        answer = own(self, actor, ctrlKeyPressed, forContextMenu)
        page = None if ctrlKeyPressed or forContextMenu else _livePage()
        if page is not None and actor is not None:
            for control in self._controls.values():
                if control.isSelected():
                    uid = getattr(control, 'graphicUuid', None) or getattr(self._graphic, 'uuid', None)
                    ref = page._tree.selectedRef()
                    if uid is not None and getattr(ref, 'uid', None) != uid:
                        page._tree.selectObject(uid)
                    break
        return answer
    _actorPicked.__wrapped__ = own
    _actorPicked.__qualname__ = f'{viewClass.__name__}._actorPicked'
    viewClass._actorPicked = _actorPicked


def _wrapOpener(viewClass, name: str, what: str) -> None:
    own = getattr(viewClass, name)

    def opener(self, *args):
        if not openGraphicEditor(self, what):
            return own(self)
        return None
    opener.__name__ = name
    opener.__qualname__ = f'{viewClass.__name__}.{name}'
    opener.__wrapped__ = own
    setattr(viewClass, name, opener)


# ---------------------------------------------------------------------- #
# the page's classes
# ---------------------------------------------------------------------- #
def install(page) -> None:
    """``page``: the module ``results_workspace_page``."""
    _installPanel(page.GraphicsObjectPanel, page)
    _installHost(page._PropertyHost)
    _installEditors(page.ResultsWorkspacePage)


def shownField(graphic) -> str:
    """The name of what the graphic is coloured by: particles have a field of their own (RG-173)."""
    options = getattr(graphic, 'renderOptions', None) or {}
    if options.get('kind') == 'dpm':
        from foamflow.base.units import field_units
        return field_units.particleLabel(str(options.get('particles.colorBy') or 'd'))
    return getattr(graphic, 'fieldDisplayName', '') or getattr(getattr(graphic, 'field', None), 'text', '') or '-'


def _installPanel(Panel, page) -> None:
    bindBefore, contourBefore = Panel.bind, Panel._onContourChangedLocal
    viaBefore = page._viaWorkspace
    unitsBefore = Panel._labelPathlineUnits
    Panel._optionsBar = None
    Panel._rowLabels = {}

    def setFactsOnly(self, on: bool) -> None:
        """The options are on the options bar: name, field, time, surfaces, and the four buttons in short rows."""
        if not on:
            return
        from foamflow.view.widgets.narrow_widgets import WrapRowLayout
        layout = self.layout()
        for name in ('_contourBox', '_vectorBox', '_pathlineBox', '_particleBox'):
            getattr(self, name).hide()
        row = QWidget(self)
        row.setObjectName('graphicButtons')
        wrap = WrapRowLayout(row)
        for button in (self._display, self._add, self._edit, self._delete):
            layout.removeWidget(button)
            wrap.addWidget(button)
        layout.insertWidget(layout.indexOf(self._summary) + 1, row)

    def bind(self, ref):
        bindBefore(self, ref)
        if self._optionsBar is not None:
            graphic = ref.payload
            items = list(getattr(graphic, 'displayItems', {}).values())
            shown = sum(1 for item in items if getattr(item, 'visibility', False))
            field = shownField(graphic)
            facts = [(self.tr('Field'), field), (self.tr('Time'), getattr(graphic, 'time', '-'))]
            if items:       # RG-173: particles need no surface
                facts.append((self.tr('Surfaces'), self.tr('{0} of {1} shown').format(shown, len(items))))
            if ref.subtitle and ref.subtitle != field:
                facts.append((self.tr('Detail'), ref.subtitle))
            self._summary.setText('<br>'.join(f'{label}: {html.escape(str(value))}' for label, value in facts))
            self._optionsBar.onBound(ref)

    def storedByTheBar(panel) -> bool:
        """The colour map, legend and range rows also serve vectors, streamlines and custom graphics now: their
        change is the graphic's, not a contour's."""
        bar, ref = getattr(panel, '_optionsBar', None), getattr(panel, '_ref', None)
        if bar is None or ref is None or ref.kind == 'contour' or panel._loading:
            return False
        if ref.payload is not None:
            bar.storeShared()
        return True

    def _viaWorkspace(panel, group, params, local):
        return None if group == 'contour' and storedByTheBar(panel) else viaBefore(panel, group, params, local)

    def _onContourChangedLocal(self, *args):
        return None if storedByTheBar(self) else contourBefore(self, *args)

    def _labelPathlineUnits(self, graphic, style):
        unitsBefore(self, graphic, style)
        from foamflow.base.graphic import stream_scale
        for name, text in (('_stepSize', stream_scale.stepLabel(graphic)),
                           ('_maxLength', stream_scale.maxLengthLabel(graphic)),
                           ('_lineWidth', stream_scale.widthLabel(graphic, style or 'line'))):
            label = self._rowLabels.get(name)
            if label is not None:
                label.setText(self.tr(text))

    Panel.setFactsOnly = setFactsOnly
    _viaWorkspace.__wrapped__ = viaBefore
    page._viaWorkspace = _viaWorkspace
    for new, before in ((bind, bindBefore), (_onContourChangedLocal, contourBefore), (_labelPathlineUnits, unitsBefore)):
        new.__wrapped__ = before
        new.__qualname__ = 'GraphicsObjectPanel.' + new.__name__
        setattr(Panel, new.__name__, new)


def _installHost(Host) -> None:
    showBefore = Host.showRef

    def showRef(self, ref):
        showBefore(self, ref)
        bar = self._graphicObject._optionsBar
        if bar is None:
            return
        shown = bar.graphic()
        if ref is None and shown is not None and not _stored(shown):
            bar.forget()
        # B6: the facts take what they need, the object list has the rest
        facts = self._stack.currentWidget() is self._graphicObjectPage
        if facts:
            width = max(200, self.width() - 4)
            layout = self._graphicObject.layout()
            layout.activate()
            need = layout.heightForWidth(width) if layout.hasHeightForWidth() else layout.sizeHint().height()
            self.setMinimumHeight(min(self.minimumHeight(), need))
            self.setMaximumHeight(max(self.minimumHeight(), need + 4))
        else:
            self.setMaximumHeight(_FREE_H)
    showRef.__wrapped__ = showBefore
    showRef.__qualname__ = '_PropertyHost.showRef'
    Host.showRef = showRef


def _stored(graphic) -> bool:
    from foamflow.base.graphic.graphics_db import GraphicsDB
    try:
        return GraphicsDB().getVisualReports().get(graphic.uuid) is graphic
    except Exception:   # noqa: BLE001 - no project open
        return False


def _installEditors(Page) -> None:
    modelessBefore = Page._showModeless
    categoryBefore = Page.setActiveCategory

    def setActiveCategory(self, *args, **kwargs):
        answer = categoryBefore(self, *args, **kwargs)
        bar = self._propertyHost._graphicObject._optionsBar
        if bar is not None:
            bar._sync()                       # plots, reports, ... have no options of a graphic
        return answer

    def _showEditor(self, editor, title: str):
        """Host an inline editor widget in a modeless window; it closes when the editor reports saved / cancelled."""
        from PySide6.QtWidgets import QVBoxLayout
        dialog = EditorWindow(self)
        dialog.setWindowTitle(title)
        box = QVBoxLayout(dialog)
        box.setContentsMargins(6, 6, 6, 6)
        box.addWidget(editor)
        for name in ('saved', 'cancelled'):
            signal = getattr(editor, name, None)
            if signal is not None:
                signal.connect(lambda *_a, d=dialog: d.close())
        makeSaveTheMainButton(dialog)
        self._showModeless(dialog)
        width = max(EDITOR_W, dialog.minimumSizeHint().width())       # one width whatever the kind
        height = max(EDITOR_H, dialog.height())
        if type(editor).__name__ == 'SurfaceEditor':
            # each kind has its own rows: the height of the kind opened before left an empty band here
            height = max(dialog.sizeHint().height(), dialog.minimumSizeHint().height())
        dialog.resize(width, height)
        placeBeside(dialog, self)
        return dialog

    def _showModeless(self, dialog) -> None:
        modelessBefore(self, dialog)
        placeBeside(dialog, self)

    for new, before in ((_showEditor, Page._showEditor), (_showModeless, modelessBefore),
                        (setActiveCategory, categoryBefore)):
        new.__wrapped__ = before
        new.__qualname__ = 'ResultsWorkspacePage.' + new.__name__
        setattr(Page, new.__name__, new)
