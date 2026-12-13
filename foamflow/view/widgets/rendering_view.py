#!/usr/bin/env python
# -*- coding: utf-8 -*-
import logging
from foamflow.mesh.mesh_model import DisplayMode
from widgets.rendering.rotation_center_widget import RotationCenterWidget
from widgets.rendering.ruler_widget import RulerWidget
from widgets.themed_icon import load_themed_icon

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QWidget
from vtkmodules.vtkRenderingCore import vtkActor

from foamflow.view.widgets.colour_field import PaletteChooser
from .rendering_view_ui import Ui_RenderingView


class RenderingView(QWidget):
    actorPicked = Signal(vtkActor, bool)
    renderingModeChanged = Signal(DisplayMode)
    viewClosed = Signal()
    meshVisibilityChanged = Signal(bool)    # the cell-edge overlay (eye toggle in the viewport chrome)
    modelVisibilityChanged = Signal(bool)   # all model surfaces (eye toggle in the viewport chrome)

    def __init__(self, parent: QWidget = None):
        super().__init__(parent)

        self._ui = Ui_RenderingView()
        self._ui.setupUi(self)

        self._applyIcons()
        # WP-41: the glyphs are tinted from the palette, so re-tint them when the
        # theme changes (they went invisible on the light bars of a free layout).
        try:
            from foamflow.view.theming import themeManager
            themeManager.themeChanged.connect(self._applyIcons)
        except Exception:  # noqa: BLE001  theming not set up (tools, tests)
            logging.getLogger(__name__).debug('__init__: ignored', exc_info=True)

        self._view = self._ui.view

        self._rotationCenter = None
        self._meshVisible = True
        self._modelVisible = True

        self._dialog = None

        self._updateBGButtonStyle(self._ui.bg1, QColor.fromRgbF(*self._view.background1()))
        self._updateBGButtonStyle(self._ui.bg2, QColor.fromRgbF(*self._view.background2()))

        for mode in DisplayMode:
            self._ui.renderingMode.setItemData(mode.value, mode)

        # Class name of "RenderingView" is used
        # not to call the method of my children
        # but to call my own method
        RenderingView._connectSignalsSlots(self)
        self._ui.axis.setChecked(True)   # the mockup's corner triad is on by default
        from foamflow.view.theming import themeManager
        themeManager.themeChanged.connect(self._syncBGSwatches)

    def view(self):
        return self._view

    def close(self):
        self._view.close()
        return super().close()

    def renderingMode(self):
        return self._ui.renderingMode.currentData()

    def addActor(self, actor: vtkActor):
        self._view.addActor(actor)

    def removeActor(self, actor):
        self._view.removeActor(actor)

    def refresh(self):
        self._view.refresh()

    def fitCamera(self):
        self._view.fitCamera()

    def isMeshVisible(self) -> bool:
        return self._meshVisible

    def setMeshVisible(self, visible: bool) -> None:
        """Show or hide the mesh (cell edges) on the model; the display mode is kept."""
        visible = bool(visible)
        if visible != self._meshVisible:
            self._meshVisible = visible
            self.meshVisibilityChanged.emit(visible)

    def isModelVisible(self) -> bool:
        return self._modelVisible

    def setModelVisible(self, visible: bool) -> None:
        """Show or hide every surface of the model; each patch keeps its own eye."""
        visible = bool(visible)
        if visible != self._modelVisible:
            self._modelVisible = visible
            self.modelVisibilityChanged.emit(visible)

    def _connectSignalsSlots(self):
        self._ui.axis.toggled.connect(self._view.setAxisVisible)
        self._ui.cubeAxis.toggled.connect(self._view.setCubeAxisVisible)
        self._ui.ruler.toggled.connect(self._setRulerVisible)
        self._ui.fit.clicked.connect(self._view.fitCamera)
        self._ui.perspective.toggled.connect(self._view.setParallelProjection)
        self._ui.alignAxis.clicked.connect(self._view.alignCamera)
        self._ui.rotate.clicked.connect(self._view.rollCamera)
        self._ui.rotationCenter.clicked.connect(self._toggleRotationCenter)
        self._ui.renderingMode.currentIndexChanged.connect(self._renderingModeChanged)
        self._ui.bg1.clicked.connect(self._pickBackground1)
        self._ui.bg2.clicked.connect(self._pickBackground2)

        self._view.actorPicked.connect(self.actorPicked)
        self._view.viewClosed.connect(self.viewClosed)

    def _setRulerVisible(self, checked):
        if checked:
            self._ruler = RulerWidget(self._view.interactor(), self._view.renderer())
            self._ruler.on()
        else:
            self._ruler.off()
            self._ruler = None

    def _toggleRotationCenter(self, checked):
        if checked:
            self._rotationCenter = self._rotationCenter or RotationCenterWidget(self._view)
            self._rotationCenter.on()
        else:
            self._rotationCenter.off()

    def _renderingModeChanged(self, index):
        self.renderingModeChanged.emit(DisplayMode(index))

    def _pickBackground1(self):
        self._dialog = self._newBGColorDialog(
            self._ui.bg1, QColor.fromRgbF(*self._view.background1()))
        self._dialog.colorSelected.connect(self._setBackground1)
        self._dialog.open()

    def _pickBackground2(self):
        self._dialog = self._newBGColorDialog(
            self._ui.bg2, QColor.fromRgbF(*self._view.background2()))
        self._dialog.colorSelected.connect(self._setBackground2)
        self._dialog.open()

    def _newBGColorDialog(self, anchor, current: QColor):
        dialog = PaletteChooser(anchor, title=self.tr('Background colour'))
        dialog.setCurrentColor(current)
        return dialog

    def _setBackground1(self, color: QColor):
        r, g, b, a = color.getRgbF()
        self._view.setBackground1(r, g, b)
        self._updateBGButtonStyle(self._ui.bg1, color)

    def _setBackground2(self, color: QColor):
        r, g, b, a = color.getRgbF()
        self._view.setBackground2(r, g, b)
        self._updateBGButtonStyle(self._ui.bg2, color)

    def _applyIcons(self, *_):
        self._ui.axis.setIcon(load_themed_icon(':/graphicsIcons/originAxes'))
        self._ui.cubeAxis.setIcon(load_themed_icon(':/graphicsIcons/ruler.svg'))
        self._ui.ruler.setIcon(load_themed_icon(':/graphicsIcons/distance.svg'))
        self._ui.perspective.setIcon(load_themed_icon(':/graphicsIcons/2d-label-icon.svg'))
        self._ui.fit.setIcon(load_themed_icon(':/icons/expand.svg'))
        self._ui.alignAxis.setIcon(load_themed_icon(':/graphicsIcons/alignAxis.svg'))
        self._ui.rotate.setIcon(load_themed_icon(':/icons/reload.svg'))
        self._ui.rotationCenter.setIcon(load_themed_icon(':/graphicsIcons/rotationCenter'))

    def _updateBGButtonStyle(self, button, color: QColor):
        r, g, b, a = color.getRgb()
        # a small rounded swatch (mockup); the old black 1px box read as a blob
        button.setStyleSheet(
            f'QPushButton {{ background: rgb({r}, {g}, {b}); border: 1px solid rgba(128, 128, 128, 160);'
            f' border-radius: 4px; min-width: 16px; max-width: 16px; min-height: 16px; max-height: 16px;'
            f' padding: 0; margin: 0 2px; }}')

    def _syncBGSwatches(self, *_):
        # the canvas re-reads the theme's gradient on a theme change; the
        # swatches were painted once, before the theme, and stayed black
        QTimer.singleShot(0, lambda: (
            self._updateBGButtonStyle(self._ui.bg1, QColor.fromRgbF(*self._view.background1())),
            self._updateBGButtonStyle(self._ui.bg2, QColor.fromRgbF(*self._view.background2()))))


# --- App API (agent WID): the canvas tool buttons, the background picker and the Rendering
# Mode combo run the viewport / results.graphic_view operations when this canvas is the one
# those operations act on (the window's canvas, a project open). Elsewhere (a canvas built on
# its own, a second canvas) they act as before. The old wiring stays as
# _connectSignalsSlotsLocal (__wrapped__).
_rvLog = logging.getLogger(__name__)


def _providerFor(canvas, part):
    """The provider of ``part`` when it acts on ``canvas`` now, else None."""
    from foamflow.commands.shell import host
    prov = host.attached(part)
    if prov is None or not canvas.isVisible():
        return None
    try:
        from foamflow.coredb.project import Project
        if Project.instance() is None:      # routed only with a project open
            return None
        target = prov._canvas() if part == 'viewport' else prov.view()
    except Exception:  # noqa: BLE001 - no canvas there now: act as before
        return None
    return prov if target is canvas else None


def _runOp(part, op, params):
    from foamflow.commands.shell import host
    return host.via(part, op, params, lambda: None, owner=None, log=_rvLog)


def _setQuietly(widget, setter, value):
    widget.blockSignals(True)
    try:
        setter(value)
    finally:
        widget.blockSignals(False)


def _routedToggle(self, name, op, local, checked):
    """A toggle button: put it back, then let the operation set it (its provider checks the
    button, whose signal then runs ``local`` here); refused: as before."""
    button = getattr(self._ui, name)
    if getattr(self, '_opRunning', False) or _providerFor(self, 'viewport') is None:
        return local(checked)
    _setQuietly(button, button.setChecked, not checked)
    self._opRunning = True
    try:
        _runOp('viewport', op, {'visible': bool(checked)})
    finally:
        self._opRunning = False
    if button.isChecked() != bool(checked):
        _setQuietly(button, button.setChecked, checked)
        local(checked)


def _axisToggled(self, checked):
    _routedToggle(self, 'axis', 'viewport.axes.set', self._view.setAxisVisible, checked)


def _cubeAxisToggled(self, checked):
    _routedToggle(self, 'cubeAxis', 'viewport.cube_axes.set', self._view.setCubeAxisVisible, checked)


def _rulerToggled(self, checked):
    _routedToggle(self, 'ruler', 'viewport.ruler.set', self._setRulerVisible, checked)


def _rotationCenterClicked(self, checked):
    # the provider calls _toggleRotationCenter itself (the button is wired to clicked)
    _routedToggle(self, 'rotationCenter', 'viewport.rotation_center.set', self._toggleRotationCenter, checked)


def _perspectiveToggled(self, checked):
    if getattr(self, '_opRunning', False) or _providerFor(self, 'viewport') is None:
        return self._view.setParallelProjection(checked)
    self._opRunning = True
    try:
        res = _runOp('viewport', 'viewport.projection.set', {'parallel': bool(checked)})
    finally:
        self._opRunning = False
    if res is None:
        self._view.setParallelProjection(checked)


def _cameraButton(op, method):
    def slot(self, *_):
        if _providerFor(self, 'viewport') is None or _runOp('viewport', op, {}) is None:
            getattr(self._view, method)()
    slot.__name__ = '_' + method + 'Clicked'
    return slot


def _backgroundChosen(index):
    def slot(self, color: QColor):
        local = getattr(self, f'_setBackground{index}')
        if _providerFor(self, 'viewport') is None:
            return local(color)
        r, g, b, _a = color.getRgbF()
        if _runOp('viewport', 'viewport.background.colors.set', {f'color{index}': [r, g, b]}) is None:
            local(color)
    slot.__name__ = f'_background{index}Chosen'
    return slot


def _pickBackground(index):
    def slot(self):
        button = getattr(self._ui, f'bg{index}')
        current = getattr(self._view, f'background{index}')()
        self._dialog = self._newBGColorDialog(button, QColor.fromRgbF(*current))
        self._dialog.colorSelected.connect(getattr(self, f'_background{index}Chosen'))
        self._dialog.open()
    slot.__name__ = f'_pickBackground{index}'
    return slot


def _modeName(index):
    try:
        return DisplayMode(index).name[len('DISPLAY_MODE_'):].lower()
    except ValueError:
        return None


def _renderingModeIndexChanged(self, index):
    combo = self._ui.renderingMode
    previous = getattr(self, '_modeIndex', None)
    name = _modeName(index)
    if (getattr(self, '_opRunning', False) or previous is None or name is None
            or _providerFor(self, 'results_graphic') is None):
        self._modeIndex = index
        return self._renderingModeChanged(index)
    _setQuietly(combo, combo.setCurrentIndex, previous)
    self._opRunning = True
    try:
        _runOp('results_graphic', 'results.graphic_view.rendering_mode_set', {'mode': name})
    finally:
        self._opRunning = False
    if combo.currentIndex() != index:      # refused: as before
        _setQuietly(combo, combo.setCurrentIndex, index)
        self._modeIndex = index
        self._renderingModeChanged(index)


def _connectSignalsSlots(self):
    ui = self._ui
    ui.axis.toggled.connect(self._axisToggled)
    ui.cubeAxis.toggled.connect(self._cubeAxisToggled)
    ui.ruler.toggled.connect(self._rulerToggled)
    ui.fit.clicked.connect(self._fitClicked)
    ui.perspective.toggled.connect(self._perspectiveToggled)
    ui.alignAxis.clicked.connect(self._alignClicked)
    ui.rotate.clicked.connect(self._rollClicked)
    ui.rotationCenter.clicked.connect(self._rotationCenterClicked)
    self._modeIndex = ui.renderingMode.currentIndex()
    ui.renderingMode.currentIndexChanged.connect(self._renderingModeIndexChanged)
    ui.bg1.clicked.connect(self._pickBackground1)
    ui.bg2.clicked.connect(self._pickBackground2)

    self._view.actorPicked.connect(self.actorPicked)
    self._view.viewClosed.connect(self.viewClosed)


def _installRoutes():
    old = RenderingView._connectSignalsSlots
    for name, fn in (('_axisToggled', _axisToggled), ('_cubeAxisToggled', _cubeAxisToggled),
                     ('_rulerToggled', _rulerToggled), ('_rotationCenterClicked', _rotationCenterClicked),
                     ('_perspectiveToggled', _perspectiveToggled),
                     ('_fitClicked', _cameraButton('viewport.camera.fit', 'fitCamera')),
                     ('_alignClicked', _cameraButton('viewport.camera.snap_axis', 'alignCamera')),
                     ('_rollClicked', _cameraButton('viewport.camera.roll', 'rollCamera')),
                     ('_background1Chosen', _backgroundChosen(1)), ('_background2Chosen', _backgroundChosen(2)),
                     ('_renderingModeIndexChanged', _renderingModeIndexChanged)):
        fn.__name__ = name
        fn.__qualname__ = 'RenderingView.' + name
        setattr(RenderingView, name, fn)
    for name, fn in (('_pickBackground1', _pickBackground(1)), ('_pickBackground2', _pickBackground(2))):
        setattr(RenderingView, name + 'Local', getattr(RenderingView, name))
        fn.__qualname__ = 'RenderingView.' + name
        fn.__wrapped__ = getattr(RenderingView, name + 'Local')
        setattr(RenderingView, name, fn)
    RenderingView._connectSignalsSlotsLocal = old
    _connectSignalsSlots.__qualname__ = 'RenderingView._connectSignalsSlots'
    _connectSignalsSlots.__wrapped__ = old
    RenderingView._connectSignalsSlots = _connectSignalsSlots


_installRoutes()


# ==== step 4 S5 tail block (FF-0416) ======================================================================
# Appended so no register-cited line above moves. A view has no ruler until one is shown, so hiding
# the ruler first (the toolbar toggle, viewport.ruler.set false) is a no-op, not an AttributeError.
RenderingView._ruler = None
_setRulerVisibleUnguarded = RenderingView._setRulerVisible


def _setRulerVisible(self, checked):
    if not checked and self._ruler is None:
        return
    _setRulerVisibleUnguarded(self, checked)


_setRulerVisible.__name__ = '_setRulerVisible'
_setRulerVisible.__qualname__ = 'RenderingView._setRulerVisible'
_setRulerVisible.__wrapped__ = _setRulerVisibleUnguarded
RenderingView._setRulerVisible = _setRulerVisible
# ==== end of the step 4 S5 tail block ====================================================================
