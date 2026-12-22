#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""The options bar of the selected graphic (R11.26, plan section B).

A vertical bar at the right edge of the view, on the shell's own right edge bar
(same look, hover, pin and hide as the viewport toolbar). Its buttons are the
option groups of the selected graphic; a button opens its group beside the bar,
one at a time. The option widgets are the ones ``GraphicsObjectPanel`` built:
they are PLACED here, with their own slots and commands, not written again.

``OptionsBar``    what the bar shows for which graphic; owned by ViewportTools
``OptionsRail``   the buttons (seated by ``ViewportChrome.setRightWidget``)
``OptionsPanel``  the open group, an overlay left of the bar

Options the side panel did not have (show the legend, the surfaces list,
opacity, one colour, edges) are stored through ``results.graphic_edit.*``, the
operations the full editor uses.
"""
from __future__ import annotations

import asyncio
import logging

from PySide6.QtCore import QEvent, QObject, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QAbstractButton, QAbstractSpinBox, QCheckBox, QFormLayout, QFrame, QGridLayout,
                               QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QPushButton, QScrollArea,
                               QSizePolicy, QSpinBox, QToolButton, QVBoxLayout, QWidget)

logger = logging.getLogger(__name__)

BAR_W = 64              # the right edge bar while it carries the option buttons
PANEL_W = 345
GAP = 8
TOP_BELOW_DISPLAY = 46  # the "Display" button keeps the corner; the bar starts under it
WIDE_VIEW_W = 1500      # narrower windows: the group lies over the view, nothing is re-centred
MAX_SURFACE_ROWS = 14

#: group key -> icon
ICONS = {'contour': 'aperture-outline', 'vectors': 'navigate-outline', 'streamlines': 'water-outline',
         'particles': 'ellipsis-horizontal-circle-outline', 'mesh': 'grid-outline',
         'colours': 'color-palette-outline', 'legend': 'list-outline', 'range': 'swap-vertical-outline',
         'surfaces': 'layers-outline', 'look': 'eye-outline', 'section': 'cut-outline', 'all': 'options-outline'}
_COLOURED = ('colours', 'legend', 'range', 'surfaces', 'look')
#: graphic kind -> its groups, in bar order; a group a graphic has not got is not shown
GROUPS_OF = {'contour': ('contour', *_COLOURED), 'vectors': ('vectors', *_COLOURED),
             'pathlines': ('streamlines', *_COLOURED), 'particleTracks': ('particles',),
             'mesh': ('mesh', 'surfaces')}
OWN_GROUP = {'contour': 'contour', 'vectors': 'vectors', 'pathlines': 'streamlines',
             'particleTracks': 'particles', 'mesh': 'mesh'}
#: per-group moves out of the side panel's boxes: (box, [field attributes])
_MOVES = (
    ('contour', '_contourBox', ('_levels', '_contourMode', '_explicitLevels')),
    ('colours', '_contourBox', ('_colormap',)),
    ('legend', '_contourBox', ('_legendTitle', '_legendLabels', '_legendFormat', '_legendOrientation')),
    ('range', '_contourBox', ('_useRange', '_rangeMin', '_rangeMax', '_clip')),
    ('vectors', '_vectorBox', ('_vectorScale', '_vectorStyle', '_vectorMax', '_vectorSampling', '_vectorStride',
                               '_vectorFixed', '_vectorColorBy', '_vectorClampMin', '_vectorClampMax')),
    ('streamlines', '_pathlineBox', ('_stepSize', '_maxSteps', '_maxLength', '_accuracy', '_tolerance',
                                     '_lineStyle', '_lineWidth', '_pathPattern', '_pathArrows',
                                     '_pathArrowSpacing', '_direction')),
    ('particles', '_particleBox', ('_particleCloud', '_showParticles', '_particleSpheres', '_showTracks',
                                   '_sizeByD', '_particleSizeScale', '_particleFixedSize', '_particleEveryNth',
                                   '_particleMaxCount', '_trackStyle', '_particleTubeRadius',
                                   '_historyLength')),
)
_BOXES = ('_contourBox', '_vectorBox', '_pathlineBox', '_particleBox')
_LEGEND_KEYS = ('colormap.title', 'colormap.labels', 'colormap.format', 'colormap.orientation', 'colormap.show')


def _tokens() -> dict:
    from foamflow.view.shell.viewport_chrome import _chromeColors
    return _chromeColors()


def _panelStyle() -> str:
    c = _tokens()
    return (f'QFrame#results\\.optionsPanel {{ background: {c["bg"]}; border: 0; }}'
            f'QFrame#results\\.optionsPanel QLabel {{ color: {c["tx"]}; }}'
            f'QLabel#results\\.optionsPanel\\.name {{ font-weight: 600; }}'
            f'QFrame#results\\.optionsPanel QLabel#results\\.optionsPanel\\.field {{ color: {c["mu"]}; }}'
            f'QFrame#results\\.optionsPanel QLabel#results\\.optionsPanel\\.title'
            f' {{ color: {c["ac"]}; font-weight: 600; }}'
            f'QFrame[optionsRule="true"] {{ background: {c["bd"]}; border: 0; }}'
            f'QFrame#results\\.optionsPanel QScrollArea, QWidget#results\\.optionsPanel\\.body'
            f' {{ background: transparent; border: 0; }}'
            f'QToolButton#results\\.optionsPanel\\.close {{ border: 0; border-radius: 4px; padding: 2px; }}'
            f'QToolButton#results\\.optionsPanel\\.close:hover {{ background: {c["hv"]}; }}')


def _icon(name: str):
    from foamflow.view.shell.viewport_chrome import _icon as chromeIcon
    return chromeIcon(name)


def _rule(parent) -> QFrame:
    line = QFrame(parent)
    line.setProperty('optionsRule', True)
    line.setFixedHeight(1)
    return line


# ---------------------------------------------------------------------- #
class OptionsRail(QWidget):
    """The buttons: the graphic's groups, a rule, "All..."."""

    groupClicked = Signal(str)
    allClicked = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName('results.optionsBar')
        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 0, 4, 0)
        lay.setSpacing(2)
        texts = {'contour': self.tr('Contour'), 'vectors': self.tr('Vectors'),
                 'streamlines': self.tr('Lines'), 'particles': self.tr('Particles'),
                 'mesh': self.tr('Mesh'), 'colours': self.tr('Colours'), 'legend': self.tr('Legend'),
                 'range': self.tr('Range'), 'surfaces': self.tr('Surfaces'), 'look': self.tr('Look'),
                 'section': self.tr('Section'), 'all': self.tr('All...')}
        self._buttons: dict[str, QToolButton] = {}
        for key, text in texts.items():
            if key == 'all':
                from foamflow.view.shell.viewport_chrome import _Sep
                self._sep = _Sep(vertical=False, parent=self, object_name='results.optionsBar.rule')
                lay.addWidget(self._sep, 0, Qt.AlignmentFlag.AlignHCenter)
            b = QToolButton(self)
            b.setObjectName(f'results.options.{key}')
            b.setProperty('optionsButton', True)
            b.setText(text)
            b.setIcon(_icon(ICONS[key]))
            b.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            if key == 'all':
                b.setToolTip(self.tr('Every option of this graphic, in its own window'))
                b.clicked.connect(lambda _c=False: self.allClicked.emit())
            else:
                b.setCheckable(True)
                b.setToolTip(self.tr('Show or hide the options: {0}').format(text))
                b.clicked.connect(lambda _c=False, k=key: self.groupClicked.emit(k))
            lay.addWidget(b, 0, Qt.AlignmentFlag.AlignHCenter)
            self._buttons[key] = b

    def button(self, key: str) -> QToolButton:
        return self._buttons[key]

    def shownKeys(self) -> list:
        return [k for k, b in self._buttons.items() if not b.isHidden()]

    def setKeys(self, keys) -> None:
        for key, b in self._buttons.items():
            b.setVisible(key in keys)
        self._sep.setVisible('all' in keys and len(tuple(keys)) > 1)
        self.updateGeometry()

    def setCompact(self, on: bool) -> None:
        """Icons only: a view too narrow for the toolbar in one row puts its tools above these buttons."""
        if bool(on) == getattr(self, '_compact', False):
            return
        self._compact = bool(on)
        for b in self._buttons.values():
            b.setProperty('optionsCompact', self._compact)
            b.setProperty('shellFixedSize', None)
            b.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly if on
                                 else Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
            b.style().unpolish(b)
            b.style().polish(b)
        self.updateGeometry()

    def setOpenKey(self, key) -> None:
        for k, b in self._buttons.items():
            if b.isCheckable():
                b.setChecked(k == key)


# ---------------------------------------------------------------------- #
class OptionsPanel(QFrame):
    """The open group: the graphic's name, the group's rows, two buttons."""

    closeClicked = Signal()
    copyClicked = Signal()
    resetClicked = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName('results.optionsPanel')
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._place = None       # () -> (right edge, top, room), given by the owner
        self._current = None
        outer = QVBoxLayout(self)
        outer.setContentsMargins(12, 8, 12, 12)
        outer.setSpacing(8)
        head = QHBoxLayout()
        head.setSpacing(8)
        self._icon = QLabel(self)
        self._icon.setFixedSize(16, 16)
        self._name = QLabel('', self)
        self._name.setObjectName('results.optionsPanel.name')
        from foamflow.view.widgets.narrow_widgets import ElidedLabel
        self._field = ElidedLabel('')
        self._field.setObjectName('results.optionsPanel.field')
        self._close = QToolButton(self)
        self._close.setObjectName('results.optionsPanel.close')
        self._close.setIcon(_icon('close-outline'))
        self._close.setToolTip(self.tr('Close these options'))
        self._close.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._close.clicked.connect(lambda _c=False: self.closeClicked.emit())
        head.addWidget(self._icon)
        head.addWidget(self._name)
        head.addWidget(self._field, 1)
        head.addWidget(self._close)
        outer.addLayout(head)
        outer.addWidget(_rule(self))
        self._title = QLabel('', self)
        self._title.setObjectName('results.optionsPanel.title')
        outer.addWidget(self._title)
        self._body = QWidget()
        self._body.setObjectName('results.optionsPanel.body')
        self._bodyLayout = QVBoxLayout(self._body)
        self._bodyLayout.setContentsMargins(0, 0, 0, 0)
        # scrolls only when the window is lower than the group; the panel is otherwise as tall as its rows
        self._scroll = QScrollArea(self)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll.setWidgetResizable(True)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._scroll.setWidget(self._body)
        outer.addWidget(self._scroll, 1)
        self._footRule = _rule(self)
        outer.addWidget(self._footRule)
        self._foot = QWidget(self)
        foot = QGridLayout(self._foot)
        foot.setContentsMargins(0, 0, 0, 0)
        foot.setSpacing(8)
        self.copyButton = QPushButton(self.tr('Copy settings to...'), self._foot)
        self.copyButton.setObjectName('results.options.copy')
        self.copyButton.clicked.connect(lambda _c=False: self.copyClicked.emit())
        self.resetButton = QPushButton(self.tr('Reset'), self._foot)
        self.resetButton.setObjectName('results.options.reset')
        self.resetButton.setToolTip(self.tr('Put the options shown here back to their defaults'))
        self.resetButton.clicked.connect(lambda _c=False: self.resetClicked.emit())
        foot.addWidget(self.copyButton, 1, 0)
        foot.addWidget(self.resetButton, 1, 1)
        foot.setColumnStretch(0, 1)
        foot.setColumnStretch(1, 1)
        self._footGrid = foot
        outer.addWidget(self._foot)
        self.hide()
        from foamflow.view.theming.live import bindStyleSheet
        bindStyleSheet(self, _panelStyle)

    def addExtraButton(self, button) -> None:
        """``Advanced Settings...`` keeps its place above the two buttons (vectors, streamlines, particles)."""
        self._footGrid.addWidget(button, 0, 0, 1, 2)

    def addGroup(self, widget) -> None:
        widget.setParent(self._body)
        self._bodyLayout.addWidget(widget)
        widget.hide()

    def removeGroup(self, widget) -> None:
        self._bodyLayout.removeWidget(widget)

    def setHeader(self, name: str, field: str) -> None:
        self._name.setText(name)
        self._field.setText(field)

    def showGroup(self, widget, title: str, icon: str, foot: bool = True) -> None:
        from foamflow.view.widgets.layout_items import layoutWidgets
        for w in layoutWidgets(self._bodyLayout):
            w.setVisible(w is widget)
        self._current = widget
        widget.installEventFilter(self)
        self._title.setText(title)
        self._icon.setPixmap(_icon(icon).pixmap(QSize(16, 16)))
        self._foot.setVisible(foot)
        self._footRule.setVisible(foot)
        self.show()
        self.refit()
        QTimer.singleShot(0, self, self.refit)       # once the rows have their widths

    def eventFilter(self, watched, event) -> bool:
        """Rows that open or close inside the shown group (More... of the section plane) change the panel's size."""
        if event.type() == QEvent.Type.LayoutRequest and watched is self._current:
            QTimer.singleShot(0, self, self.refit)
        return False

    def current(self):
        return self._current

    def setPlacer(self, placer) -> None:
        self._place = placer

    def groupWidth(self) -> int:
        """345 px, or what a wider group (the section plane's fields) needs."""
        margins = self.layout().contentsMargins()
        need = 0 if self._current is None else self._current.minimumSizeHint().width()
        return max(PANEL_W, need + margins.left() + margins.right())

    def refit(self) -> None:
        """As tall as the group's rows, beside the bar, inside the view."""
        if self._place is None or self.isHidden() or self._current is None:
            return
        right, top, room = self._place()
        width = self.groupWidth()
        margins = self.layout().contentsMargins()
        inner = width - margins.left() - margins.right()
        self.ensurePolished()
        self._body.layout().activate()
        lay = self._body.layout()
        want = lay.heightForWidth(inner) if lay.hasHeightForWidth() else lay.sizeHint().height()
        self._scroll.setMinimumHeight(0)
        self._scroll.setMaximumHeight(16777215)
        self._scroll.setFixedHeight(max(40, want))
        self.layout().invalidate()
        height = self.layout().sizeHint().height()
        if height > room > 0:
            width += self._scroll.verticalScrollBar().sizeHint().width()       # beside the fields, not over them
            self._scroll.setFixedHeight(max(40, want - (height - room)))
            self.layout().invalidate()
            height = self.layout().sizeHint().height()
        self.resize(width, height)
        x, y = right - width, top
        parent = self.parentWidget()
        if self.isWindow() and parent is not None:
            from PySide6.QtCore import QPoint
            g = parent.mapToGlobal(QPoint(x, y))
            x, y = g.x(), g.y()
        self.move(x, y)
        self.raise_()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        try:       # a sibling of the native canvas cannot paint see-through corners
            from foamflow.view.shell.backdrop import smoothRoundedEdges
            smoothRoundedEdges(self, lambda w: 1, fill='toolbar.bg')
        except Exception:   # noqa: BLE001
            logger.debug('options panel corners not drawn', exc_info=True)


# ---------------------------------------------------------------------- #
class OptionsBar(QObject):
    """What the bar shows. ``changed``: its place on the view changed (the shell lays the view out again)."""

    changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.rail = OptionsRail()
        self.panel = OptionsPanel()
        self.panel.optionsBar = self
        self._page = None
        self._side = None               # the side panel whose option widgets live here
        self._ref = None
        self._openKey = None
        self._asked = False             # the first graphic of a session opens its first group
        self._pageShown = False
        self._section = None
        self._forms: dict[str, QWidget] = {}
        self._loading = False
        self._watched = None
        self.rail.groupClicked.connect(self.toggleGroup)
        self.rail.allClicked.connect(self._openAll)
        self.panel.closeClicked.connect(self.closeGroup)
        self.panel.copyClicked.connect(self._copySettings)
        self.panel.resetClicked.connect(self.resetGroup)

    # -- the page ---------------------------------------------------------- #
    def page(self):
        return self._page

    def attachPage(self, page) -> bool:
        """Take the option rows of ``page``'s side panel (once per page)."""
        side = getattr(getattr(page, '_propertyHost', None), '_graphicObject', None)
        if side is None:
            return False
        if side is self._side:
            return True
        for widget in self._forms.values():       # another project's page: its rows went with it
            self.panel.removeGroup(widget)
            widget.setParent(None)
            widget.deleteLater()
        self._forms = {}
        self._page, self._side, self._ref = page, side, None
        self._build(side)
        side._optionsBar = self
        side.setFactsOnly(True)
        page.destroyed.connect(self._pageGone)
        if getattr(side, '_ref', None) is not None and side._ref.payload is not None:
            self.onBound(side._ref)
        self._sync()
        return True

    def _pageGone(self, *_args) -> None:
        self._page = self._side = self._ref = None
        self._openKey = None
        try:
            self.panel.hide()
            self._sync()
        except RuntimeError:
            logger.debug('the options bar went with its page', exc_info=True)

    def _build(self, side) -> None:
        for key in ('contour', 'vectors', 'streamlines', 'particles', 'colours', 'legend', 'range'):
            self._forms[key] = QWidget()
            self._form(key)
        from foamflow.view.widgets.narrow_widgets import WrapCheckBox
        self._legendShow = WrapCheckBox(self.tr('Show the legend'))
        self._legendShow.setObjectName('legendShow')
        self._legendShow.toggled.connect(
            lambda on: self._store(render_options={'colormap.show': 'true' if on else 'false'}))
        self._forms['legend'].layout().addRow(self._legendShow)
        side._rowLabels = {}
        for key, box, names in _MOVES:
            source = getattr(side, box).layout()
            for name in names:
                field = getattr(side, name)
                if source.indexOf(field) < 0:             # the numbers row wraps its text field
                    field = field.parentWidget()
                label = source.labelForField(field)
                source.removeWidget(field)
                if label is not None:
                    source.removeWidget(label)
                    self._forms[key].layout().addRow(label, field)
                    side._rowLabels[name] = label
                else:
                    self._forms[key].layout().addRow(field)
                field.show()
        for name in ('_explicitLevels', '_vectorColorBy'):
            getattr(side, name).setMinimumWidth(0)
        self._contourEdges = self._edgeBox('contourEdges')
        self._forms['contour'].layout().addRow(self._contourEdges)
        self._buildSurfaces()
        self._buildLook()
        self.panel.addExtraButton(side._settings)
        for widget in self._forms.values():
            _slim(widget)
            self.panel.addGroup(widget)

    def _form(self, key) -> QFormLayout:
        form = QFormLayout(self._forms[key])
        form.setContentsMargins(0, 0, 0, 0)
        form.setVerticalSpacing(8)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        return form

    def _edgeBox(self, name) -> QCheckBox:
        box = QCheckBox(self.tr('Edge lines'))
        box.setObjectName(name)
        box.setToolTip(self.tr('Draw the edges of the cells on the surfaces'))
        box.toggled.connect(lambda on: self._storeItems(edges=bool(on)))
        return box

    def _buildSurfaces(self) -> None:
        self._forms['surfaces'] = QWidget()
        lay = QVBoxLayout(self._forms['surfaces'])
        lay.setContentsMargins(0, 0, 0, 0)
        self._surfaceList = QListWidget()
        self._surfaceList.setObjectName('optionsSurfaces')
        self._surfaceList.setToolTip(self.tr('The surfaces this graphic is drawn on (at least one)'))
        self._surfaceList.itemChanged.connect(self._onSurfaceChecked)
        lay.addWidget(self._surfaceList)

    def _buildLook(self) -> None:
        self._forms['look'] = QWidget()
        form = self._form('look')
        self._opacity = QSpinBox()
        self._opacity.setObjectName('lookOpacity')
        self._opacity.setRange(0, 100)
        self._opacity.setSuffix(' %')
        self._opacity.setKeyboardTracking(False)
        self._opacity.valueChanged.connect(lambda v: self._storeItems(opacity=v / 100.0))
        form.addRow(self.tr('Opacity'), self._opacity)
        self._oneColour = QCheckBox(self.tr('One colour'))
        self._oneColour.setObjectName('lookOneColour')
        self._oneColour.setToolTip(self.tr('Paint the surfaces in one colour instead of the field values'))
        self._oneColour.toggled.connect(self._onOneColour)
        form.addRow(self._oneColour)
        from foamflow.view.widgets.colour_field import ColourField
        self._colour = ColourField()
        self._colour.setObjectName('lookColour')
        self._colour.colourChanged.connect(lambda c: self._storeItems(color=c.name()))
        form.addRow(self.tr('Colour'), self._colour)
        self._faces = QCheckBox(self.tr('Filled faces'))
        self._faces.setObjectName('lookFaces')
        self._faces.toggled.connect(lambda on: self._storeItems(faces=bool(on)))
        form.addRow(self._faces)
        self._frontHidden = QCheckBox(self.tr('Hide the sides that face you'))
        self._frontHidden.setObjectName('lookHideFront')
        self._frontHidden.setToolTip(self.tr('See the inside of a closed surface'))
        self._frontHidden.toggled.connect(lambda on: self._storeItems(frontFaceCulling=bool(on)))
        form.addRow(self._frontHidden)
        self._lookEdges = self._edgeBox('lookEdges')
        form.addRow(self._lookEdges)

    # -- what is shown ------------------------------------------------------ #
    def graphic(self):
        return getattr(self._ref, 'payload', None)

    def kind(self) -> str:
        return getattr(self._ref, 'kind', '') or ''

    def openKey(self):
        return self._openKey

    def keys(self) -> tuple:
        """The bar's buttons now, in order."""
        out = ()
        if self._ref is not None and self._categoryHasOptions():
            out = GROUPS_OF.get(self.kind(), tuple(k for k in _COLOURED if k != 'surfaces') + ('surfaces',))
        if self._section is not None:
            out = (*out, 'section')
        if self._ref is not None and out and self._categoryHasOptions():
            out = (*out, 'all')
        return out

    def _categoryHasOptions(self) -> bool:
        """The bar belongs to the graphics and surfaces lists; plots, reports, ... have no options of a graphic."""
        from .results_object import ResultsCategory
        category = self._page.activeCategory() if hasattr(self._page, 'activeCategory') else None
        return category in (None, ResultsCategory.GRAPHICS, ResultsCategory.SURFACES)

    def wanted(self) -> bool:
        """The bar has something to show on this page."""
        return self._pageShown and bool(self.keys())

    def groupOpen(self) -> bool:
        return self.wanted() and self._openKey is not None

    def setPageShown(self, on: bool) -> None:
        self._pageShown = bool(on)
        self._sync()

    def onBound(self, ref) -> None:
        """The side panel was filled for ``ref``: a graphic was selected in the list or on the picture, or it
        changed. The group in use stays; the graphic's own group follows its kind."""
        if self._side is None:
            return
        newKind = ref.kind != self.kind()
        self._ref = ref
        side = self._side
        for box in _BOXES:
            getattr(side, box).hide()
        graphic, items = ref.payload, list(getattr(ref.payload, 'displayItems', {}).values())
        self._loading = side._loading = True
        try:
            if ref.kind != 'contour':
                self._bindShared(side, graphic)
            options = getattr(graphic, 'renderOptions', None) or {}
            self._legendShow.setChecked(str(options.get('colormap.show', 'true')).lower() != 'false')
            self._bindLook(ref, items)
            self._bindSurfaces(graphic)
        finally:
            self._loading = side._loading = False
        self._watch(graphic)
        self.panel.setHeader(getattr(graphic, 'name', '') or ref.title, self._fieldText(graphic))
        if newKind and self._openKey in OWN_GROUP.values():
            self._openKey = OWN_GROUP.get(ref.kind)
        if not self._asked:
            self._asked = True
            self._openKey = self.keys()[0] if self.keys() else None
        self._sync()

    def forget(self) -> None:
        """The graphic is gone (deleted, or another project)."""
        self._ref = None
        self._sync()

    @staticmethod
    def _fieldText(graphic) -> str:
        from .page_layout import shownField
        return shownField(graphic)

    @staticmethod
    def _bindShared(side, graphic) -> None:
        """Colour map, legend and range of a graphic that is not a contour (the side panel shows them only for
        contours; vectors and streamlines are coloured the same way)."""
        from foamflow.base.graphic.color_scheme import DEFAULT_COLORMAP
        side._colormap.setCurrentIndex(max(0, side._colormap.findData(
            getattr(graphic, 'colorScheme', DEFAULT_COLORMAP))))
        options = getattr(graphic, 'renderOptions', None) or {}
        side._legendTitle.setText(str(options.get('colormap.title',
                                                  getattr(graphic, 'fieldDisplayName', '') or '')))
        side._legendLabels.setValue(side._propInt(options, 'colormap.labels', 5))
        side._legendFormat.setText(str(options.get('colormap.format', '%-#6.5g')))
        from foamflow.view.results.graphics import legend_units
        side._legendNumberRow.setLegend(lambda: legend_units.legendNumbers(graphic))
        side._legendOrientation.setCurrentIndex(max(0, side._legendOrientation.findData(
            options.get('colormap.orientation', 'horizontal'))))
        manual = bool(getattr(graphic, 'useCustomRange', False))
        side._useRange.setChecked(manual)
        side._showRangeFields(manual, graphic)
        side._clip.setChecked(bool(getattr(graphic, 'clipToRange', False)))

    def _bindLook(self, ref, items) -> None:
        first = items[0] if items else None
        for widget in (self._contourEdges, self._opacity, self._oneColour, self._faces, self._frontHidden,
                       self._lookEdges):
            widget.setEnabled(first is not None)
        edges = bool(getattr(first, 'edges', False))
        self._contourEdges.setChecked(edges)
        self._lookEdges.setChecked(edges)
        self._forms['look'].layout().setRowVisible(self._lookEdges, ref.kind != 'contour')
        self._opacity.setValue(int(round(float(getattr(first, 'opacity', 1) or 0) * 100)))
        solid = bool(getattr(first, 'solidColor', False))
        self._oneColour.setChecked(solid)
        self._colour.setColour(getattr(first, 'color', None) or QColor('#ffffff'))
        self._colour.setEnabled(first is not None and solid)
        self._faces.setChecked(bool(getattr(first, 'faces', True)))
        self._frontHidden.setChecked(bool(getattr(first, 'frontFaceCulling', False)))

    def _bindSurfaces(self, graphic) -> None:
        try:
            from foamflow.base.scaffold.scaffolds_db import ScaffoldsDB
            scaffolds = ScaffoldsDB().getScaffolds()
        except Exception:   # noqa: BLE001 - no project open
            scaffolds = {}
        shown = getattr(graphic, 'displayItems', None) or {}
        self._surfaceList.clear()
        for uid, scaffold in sorted(scaffolds.items(), key=lambda kv: str(kv[1].name).lower()):
            row = QListWidgetItem(scaffold.name, self._surfaceList)
            row.setData(Qt.ItemDataRole.UserRole, str(uid))
            row.setFlags(row.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            row.setCheckState(Qt.CheckState.Checked if uid in shown else Qt.CheckState.Unchecked)
        rows = max(1, min(MAX_SURFACE_ROWS, self._surfaceList.count()))
        height = max(self._surfaceList.sizeHintForRow(0), 18)
        self._surfaceList.setFixedHeight(rows * height + 2 * self._surfaceList.frameWidth() + 2)

    # -- open and close ----------------------------------------------------- #
    def toggleGroup(self, key: str) -> None:
        self.closeGroup() if self._openKey == key else self.openGroup(key)

    def openGroup(self, key: str) -> bool:
        if key not in self.keys() or key == 'all':
            self.rail.setOpenKey(self._openKey)
            return False
        self._openKey = key
        self._sync()
        return True

    def closeGroup(self) -> None:
        self._openKey = None
        self._sync()

    def reveal(self, widget) -> bool:
        """Open the group ``widget`` is in (the visible steps of a command point at it)."""
        for key, form in self._forms.items():
            if form is widget or form.isAncestorOf(widget):
                if key == 'look' and self.kind() == 'mesh':
                    key = 'mesh'
                return self.openGroup(key)
        if self._section is not None and (self._section is widget or self._section.isAncestorOf(widget)):
            return self.openGroup('section')
        return False

    def _sync(self) -> None:
        keys = self.keys()
        if self._openKey is not None and self._openKey not in keys and keys and self._categoryHasOptions():
            self._openKey = None
        self.rail.setKeys(keys)
        self.rail.setOpenKey(self._openKey if self.groupOpen() else None)
        if self.groupOpen() and self._openKey in keys:
            self._showOpenGroup()
        else:
            self.panel.hide()
        self.changed.emit()

    def _showOpenGroup(self) -> None:
        key = self._openKey
        if key == 'section':
            self.panel.setHeader(self.tr('Section plane'), '')
            self.panel.showGroup(self._section, '', ICONS[key], foot=False)
            self.panel._title.hide()
            return
        graphic = self.graphic()
        self.panel.setHeader(getattr(graphic, 'name', '') or self._ref.title, self._fieldText(graphic))
        self.panel._title.show()
        titles = {'contour': self.tr('Contour'), 'vectors': self.tr('Vectors'),
                  'streamlines': self.tr('Streamlines'), 'particles': self.tr('Particles'),
                  'mesh': self.tr('Mesh'), 'colours': self.tr('Colours'), 'legend': self.tr('Legend'),
                  'range': self.tr('Range'), 'surfaces': self.tr('Surfaces'), 'look': self.tr('Look')}
        self.panel.showGroup(self._forms['look' if key == 'mesh' else key], titles[key], ICONS[key])
        self.panel.resetButton.setEnabled(key != 'surfaces')
        self._side._settings.setVisible(self.kind() in ('vectors', 'pathlines', 'particleTracks')
                                        and key == OWN_GROUP.get(self.kind()))
        self.panel.refit()

    # -- the section plane's fields (RG-67) --------------------------------- #
    def seatSection(self, panel) -> bool:
        """The section tool's panel becomes the group "Section" and opens."""
        if self._side is None or not self._pageShown:
            return False
        self._section = panel
        panel.setStyleSheet('')            # the group's own frame is round it now
        panel.setMinimumWidth(0)
        panel.setMaximumWidth(16777215)
        panel.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        self.panel.addGroup(panel)
        self._beforeSection = self._openKey
        self._openKey = 'section'
        self._sync()
        return True

    def unseatSection(self, panel) -> None:
        if self._section is not panel or panel is None:
            return
        self.panel.removeGroup(panel)
        self._section = None
        if self._openKey == 'section':
            self._openKey = getattr(self, '_beforeSection', None)
        self._sync()

    # -- edits --------------------------------------------------------------- #
    def _store(self, patch=None, render_options=None, items=None) -> None:
        """One change through ``results.graphic_edit.apply`` (stored with the project, then redrawn)."""
        graphic = self.graphic()
        if self._loading or graphic is None:
            return
        params = {'graphic': graphic, 'patch': patch, 'render_options': render_options, 'items': items}
        params = {k: v for k, v in params.items() if v is not None}
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            self._storeNow(graphic, params)
            return
        self._spawn(self._storeAsync(graphic, params))

    def _storeNow(self, graphic, params) -> None:
        from foamflow.commands.results_graphics import client
        try:
            client.call('results.graphic_edit.save', params)
        except Exception as exc:   # noqa: BLE001 - told, and the stored values shown again
            self._notStored(graphic, exc)

    async def _storeAsync(self, graphic, params) -> None:
        from foamflow.commands.results_graphics import client
        try:
            await client.call_async('results.graphic_edit.apply', params)
        except Exception as exc:   # noqa: BLE001
            self._notStored(graphic, exc)

    def _notStored(self, graphic, exc) -> None:
        from . import results_workspace_page as page
        page._graphicNotSaved(graphic, exc)
        if graphic is self.graphic():
            self._rebind()

    def _spawn(self, coro) -> None:
        start = getattr(self._page, '_startTask', None)
        if callable(start):
            start(coro)
        else:
            from foamflow.core_utils.tasks import spawn
            spawn(coro, owner=self, name='options bar')

    def _storeItems(self, **values) -> None:
        graphic = self.graphic()
        if self._loading or graphic is None or not getattr(graphic, 'displayItems', None):
            return
        self._store(items={str(uid): dict(values) for uid in graphic.displayItems})

    def _onOneColour(self, on: bool) -> None:
        self._colour.setEnabled(bool(on))
        self._storeItems(solidColor=bool(on))

    def storeShared(self) -> None:
        """The colour map, legend and range rows of a vectors, streamlines or other coloured graphic."""
        side, graphic = self._side, self.graphic()
        if side is None or graphic is None or self._loading:
            return
        scheme = side._colormap.currentData()
        title = side._legendTitle.text().strip()
        options = {'colormap.title': title if title not in ('', getattr(graphic, 'fieldDisplayName', '')) else None,
                   'colormap.labels': str(side._legendLabels.value()),
                   'colormap.format': side._legendFormat.text().strip() or '%-#6.5g',
                   'colormap.orientation': side._legendOrientation.currentData()}
        manual = bool(side._useRange.isChecked())
        patch = {'useCustomRange': manual, 'clipToRange': bool(side._clip.isChecked())}
        if scheme is not None:
            patch['colorScheme'] = scheme.value
        if manual:
            low, high = side._rangeMin.text().strip(), side._rangeMax.text().strip()
            patch.update({k: v for k, v in (('customRangeMin', low), ('customRangeMax', high)) if v})
            from foamflow.base.units import field_units
            options[field_units.RANGE_UNIT_KEY] = field_units.shownRangeUnit()
        self._store(patch=patch, render_options=options)

    # -- surfaces ------------------------------------------------------------- #
    def _onSurfaceChecked(self, row) -> None:
        graphic = self.graphic()
        if self._loading or graphic is None:
            return
        from uuid import UUID
        uid = UUID(row.data(Qt.ItemDataRole.UserRole))
        on = row.checkState() == Qt.CheckState.Checked
        if on == (uid in graphic.displayItems):
            return
        if not on and len(graphic.displayItems) <= 1:
            self._loading = True
            try:
                row.setCheckState(Qt.CheckState.Checked)       # a graphic with no surface draws nothing
            finally:
                self._loading = False
            return
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            logger.debug('surface list change needs the window\'s event loop')
            return
        self._spawn(self._setSurface(graphic, uid, on))

    async def _setSurface(self, graphic, uid, on: bool) -> None:
        from foamflow.commands.results_graphics import client
        try:
            if not on:
                await client.item_remove(graphic, uid)
            else:
                like = self._itemLike(graphic)
                await client.call_async('results.graphic_edit.item_add', {'graphic': graphic, 'item': {
                    'scaffold': str(uid), 'itemType': like.pop('itemType', None) or 'scaffold',
                    'properties': like.pop('properties', {})}})
                # the new surface looks like the graphic's others (arrows, lines, opacity, ...)
                await client.call_async('results.graphic_edit.apply',
                                        {'graphic': graphic, 'items': {str(uid): like}})
        except Exception as exc:   # noqa: BLE001
            self._notStored(graphic, exc)

    @staticmethod
    def _itemLike(graphic) -> dict:
        """The first surface's stored values, without what belongs to that surface alone."""
        from foamflow.commands.results_graphics import ops
        items = ops.get(graphic)['items']
        like = dict(next(iter(items.values()), {}))
        like.pop('visibility', None)
        like['properties'] = {k: v for k, v in (like.get('properties') or {}).items() if not k.startswith('seed.')}
        return {k: v for k, v in like.items() if v is not None}

    # -- buttons ----------------------------------------------------------------- #
    def _openAll(self) -> None:
        if self._ref is not None and self._page is not None:
            self._page._editGraphic(self._ref.owner_uid)

    def _copySettings(self) -> None:
        """Choose graphics of the same kind and give them this one's settings (results.graphic_edit.copy_settings)."""
        from .graphic_editor_gfxb import copySettingsDialog, otherGraphics
        graphic = self.graphic()
        if graphic is None:
            return
        targets = otherGraphics(graphic)
        if not targets:
            from foamflow.view.results.graphics import results_notice
            results_notice.tell(self.tr('There is no other graphic of this kind to copy to.'))
            return
        dialog = copySettingsDialog(self.panel.window(), graphic, targets)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)

        def copyNow():
            chosen = dialog.chosen()
            if chosen:
                self._spawn(self._copyTo(graphic, chosen))
        dialog.accepted.connect(copyNow)
        dialog.open()

    async def _copyTo(self, graphic, targets) -> None:
        from foamflow.commands.results_graphics import client
        try:
            await client.copy_settings(graphic, targets)
        except Exception as exc:   # noqa: BLE001
            self._notStored(graphic, exc)

    def resetGroup(self) -> None:
        """The options of the open group back to their defaults."""
        graphic, key = self.graphic(), self._openKey
        if graphic is None:
            return
        patch, options, item = resetValues(graphic, self.kind(), key)
        items = {str(uid): item for uid in graphic.displayItems} if item else None
        self._store(patch=patch or None, render_options=options or None, items=items)
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            self._rebind()

    # -- keep up with changes made elsewhere ------------------------------------------ #
    def _watch(self, graphic) -> None:
        signal = getattr(graphic, 'instanceUpdated', None)
        if graphic is self._watched or signal is None or not hasattr(signal, 'asyncConnect'):
            return
        old, self._watched = getattr(self._watched, 'instanceUpdated', None), graphic
        if old is not None:
            try:
                old.disconnect(self._onGraphicUpdated)
            except Exception:   # noqa: BLE001 - never connected, or gone with its project
                logger.debug('options bar: the last graphic was not listened to', exc_info=True)
        signal.asyncConnect(self._onGraphicUpdated)

    async def _onGraphicUpdated(self, *_args) -> None:
        """The full editor or the API changed the graphic: show its values, unless a value is being typed."""
        try:
            focus = self.panel.focusWidget()
            typing = (focus is not None and focus.hasFocus() and self.panel.isVisible()
                      and not isinstance(focus, QAbstractButton))      # RG-171: Reset has the focus after its click
            if not typing and self._ref is not None:
                self._rebind()
        except RuntimeError:
            logger.debug('options bar gone', exc_info=True)

    def _rebind(self) -> None:
        if self._side is not None and self._ref is not None and self._ref.payload is not None:
            self._side.bind(self._ref)


def resetValues(graphic, kind: str, key: str) -> tuple:
    """(graphic values, render options, per-surface values) that put group ``key`` back to its defaults."""
    from foamflow.base.graphic.graphic import Graphic
    from foamflow.base.graphic.color_scheme import DEFAULT_COLORMAP
    patch, options, item = {}, {}, {}
    if key == 'contour':
        patch = {'numberOfLevels': Graphic.__dataclass_fields__['numberOfLevels'].default}
        item = {'edges': False, 'properties': dict.fromkeys(('contour.mode', 'contour.bands', 'contour.levels'))}
    elif key == 'colours':
        patch = {'colorScheme': DEFAULT_COLORMAP.value}
    elif key == 'legend':
        options = dict.fromkeys(_LEGEND_KEYS)
    elif key == 'range':
        patch = {'useCustomRange': False, 'clipToRange': False}
    elif key in ('look', 'mesh'):
        item = {'opacity': 1, 'solidColor': False, 'faces': True, 'frontFaceCulling': False}
        if kind != 'contour':
            item['edges'] = kind == 'mesh'
    elif key == 'vectors':
        fields = Graphic.__dataclass_fields__
        patch = {name: fields[name].default for name in ('vectorScaleFactor', 'vectorNumMax', 'vectorFixedLength')}
        item = {'properties': dict.fromkeys(('vector.style', 'vector.sampling', 'vector.stride', 'vector.colorField',
                                             'vector.clampMin', 'vector.clampMax'))}
    elif key == 'streamlines':
        from foamflow.base.graphic import stream_scale
        defaults = stream_scale.defaultsFor(stream_scale.units(graphic))
        patch = {name: defaults[name] for name in ('stepSize', 'maxSteps', 'maxLength', 'lineWidth')}
        patch['tolerance'] = Graphic.__dataclass_fields__['tolerance'].default
        item = {'streamlinesIntegrateForward': True, 'streamlinesIntegrateBackward': False,
                'properties': dict.fromkeys(('stream.style', 'stream.linePattern', 'stream.arrows',
                                             'stream.arrowSpacing', 'stream.integrator'))}
    elif key == 'particles':
        options = {k: None for k in getattr(graphic, 'renderOptions', None) or {}
                   if k.startswith('particles.') and k != 'particles.cloud'}
    return patch, options, item


def optionsBarOf(page):
    """The options bar ``page`` gave its rows to, or None (a page on its own, or no free layout)."""
    side = getattr(getattr(page, '_propertyHost', None), '_graphicObject', None)
    return getattr(side, '_optionsBar', None)


def _slim(form) -> None:
    """The rows fit the group's one width: long rows wrap, long lists and words give way."""
    from foamflow.view.widgets.narrow_widgets import fitFormsAndCombos
    fitFormsAndCombos(form, 7)
    for label in form.findChildren(QLabel):
        label.setWordWrap(True)
    for field in (*form.findChildren(QLineEdit), *form.findChildren(QAbstractSpinBox)):
        field.setMinimumWidth(0 if isinstance(field, QLineEdit) else 104 if 'Digits' in field.objectName() else 60)
