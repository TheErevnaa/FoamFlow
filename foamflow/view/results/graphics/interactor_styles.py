#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Mouse-mapping presets for the Results 3D view (G3-T3)."""
from __future__ import annotations

from PySide6.QtCore import QSettings

from widgets.rendering.rendering_widget import MouseHandler, RenderingWidget


SETTINGS_ORG = 'FOAMFlow'
SETTINGS_APP = 'FOAMFlow'
SETTINGS_KEY = 'results/mouseMappingPreset'

FLUENT = 'fluent'
PARAVIEW = 'paraview'


class ParaViewMouseHandler(MouseHandler):
    """ParaView-style left drag modifiers.

    Plain left-drag rotates, Shift+left pans, Ctrl+left dollies. Middle and
    right button behavior stays with VTK's trackball camera style.
    """
    def __init__(self, style):
        super().__init__(style)
        self._mode = None

    def _leftButtonPressed(self, x, y):
        interactor = self._style.GetInteractor()
        if interactor.GetShiftKey():
            self._mode = 'pan'
            self._style.StartPan()
            return True
        if interactor.GetControlKey():
            self._mode = 'dolly'
            self._style.StartDolly()
            return True
        self._mode = 'rotate'
        self._style.StartRotate()
        return True

    def _mouseMoved(self, x, y, px, py):
        if not self._pressed or self._mode is None:
            return False
        if self._mode == 'pan':
            self._style.Pan()
        elif self._mode == 'dolly':
            self._style.Dolly()
        else:
            self._style.Rotate()
        return True

    def _leftButtonReleased(self, x, y):
        if self._mode == 'pan':
            self._style.EndPan()
        elif self._mode == 'dolly':
            self._style.EndDolly()
        elif self._mode == 'rotate':
            self._style.EndRotate()
        self._mode = None
        return True


def currentPreset() -> str:
    settings = QSettings(SETTINGS_ORG, SETTINGS_APP)
    value = settings.value(SETTINGS_KEY, FLUENT)
    return value if value in (FLUENT, PARAVIEW) else FLUENT


def savePreset(preset: str):
    settings = QSettings(SETTINGS_ORG, SETTINGS_APP)
    settings.setValue(SETTINGS_KEY, preset if preset in (FLUENT, PARAVIEW) else FLUENT)


def applyPreset(view: RenderingWidget, preset: str):
    if preset == PARAVIEW:
        view.setMouseHandler(ParaViewMouseHandler(view.interactor().GetInteractorStyle()))
    else:
        view.resetMouseHandler()


# ---------------------------------------------------------------------------
# WP-37: Select and Probe tools (TB-RIGHT).
#
# Two real vtkInteractorStyle subclasses are swapped onto the interactor and
# Esc swaps the *same previous style object* back, so the camera mapping the
# user had (Fluent / ParaView preset observers live on that object) returns
# exactly.  Picking goes through the renderer's active camera, so it follows
# the WP-34 window-centre framing with no correction.
# ---------------------------------------------------------------------------
import logging  # noqa: E402
import math  # noqa: E402
from dataclasses import dataclass  # noqa: E402
from typing import Optional  # noqa: E402

from PySide6.QtCore import QObject, Qt, Signal  # noqa: E402
from vtkmodules.vtkCommonCore import vtkCommand  # noqa: E402
from vtkmodules.vtkInteractionStyle import vtkInteractorStyleTrackballCamera  # noqa: E402
from vtkmodules.vtkRenderingCore import vtkCellPicker, vtkPropPicker  # noqa: E402

logger = logging.getLogger(__name__)

MODE_SELECT = 'select'
MODE_PROBE = 'probe'
PICK_MODES = (MODE_SELECT, MODE_PROBE)


@dataclass
class ProbeResult:
    """What a probe found under a display position."""
    actor: object
    name: str                       # actor.GetObjectName() (the display row uuid) or ''
    position: tuple                 # world coordinates of the pick
    arrayName: Optional[str] = None
    components: Optional[tuple] = None
    value: Optional[float] = None   # scalar, or the magnitude of a vector
    where: str = ''                 # 'point' | 'cell' | ''
    cellId: int = -1                # VIEW-12: the picked cell of ``dataset``
    dataset: object = None
    fields: Optional[list] = None   # VIEW-12: every field (viewport_geometry.FieldRow)

    def text(self) -> str:
        x, y, z = plainPosition(self)
        lines = ['x %.4g  y %.4g  z %.4g' % (x, y, z)]
        if self.value is None:
            lines.append('no field on this surface')
            return '\n'.join(lines)
        display = _probeDisplay(self.arrayName)      # GH U-1/U-2: unit, Pa for p/rho
        value = display.value(self.value)
        unit = f' {display.unit}' if display.unit and display.unit != '-' else ''
        at = {'cell': ' (cell)', 'point': ' (node)'}.get(self.where, '')   # FA-A55-2
        if self.components is not None and len(self.components) > 1:
            lines.append('|%s| %.5g%s%s' % (self.arrayName or 'value', value, unit, at))
        else:
            lines.append('%s %.5g%s%s' % (self.arrayName or 'value', value, unit, at))
        return '\n'.join(lines)


def _probeDisplay(arrayName):
    from foamflow.base.units import field_units
    if not arrayName:
        return field_units.Display()
    try:
        return field_units.reportDisplay(arrayName)
    except Exception:   # noqa: BLE001 - the readout never fails on a unit
        logger.debug('probe unit not resolved', exc_info=True)
        return field_units.Display()


def _fieldAt(actor, picker):
    """(arrayName, components, magnitude-or-scalar, where) at the pick, read the
    way the mapper colours (FA-A55-2): the cell's value in cell mode, the point
    value interpolated at the pick position in point mode."""
    dataset = picker.GetDataSet()
    if dataset is None:
        return None, None, None, ''
    mapper = actor.GetMapper() if hasattr(actor, 'GetMapper') else None
    name = None
    if mapper is not None:
        try:
            name = mapper.GetArrayName() or None
        except Exception:
            name = None
    pointData, cellData = dataset.GetPointData(), dataset.GetCellData()
    order = ('point', 'cell')
    if mapper is not None and hasattr(mapper, 'GetScalarMode'):
        # VTK_SCALAR_MODE_USE_CELL_DATA (2) / USE_CELL_FIELD_DATA (4): coloured by cells
        if mapper.GetScalarMode() in (2, 4):
            order = ('cell', 'point')
    cellId = picker.GetCellId()
    for where in order:
        data = pointData if where == 'point' else cellData
        array = data.GetArray(name) if name else data.GetScalars()
        if array is None:
            continue
        comps = _pointValue(dataset, array, cellId, picker) if where == 'point'             else (tuple(array.GetTuple(cellId)) if 0 <= cellId < array.GetNumberOfTuples() else None)
        if comps is None:
            continue
        mag = comps[0] if len(comps) == 1 else math.sqrt(sum(c * c for c in comps))
        return array.GetName(), comps, mag, where
    return name, None, None, ''


def _pointValue(dataset, array, cellId, picker):
    """The point array interpolated with the picked cell's weights at the pick
    position; the nearest node's value when no cell was picked."""
    if 0 <= cellId < dataset.GetNumberOfCells():
        from foamflow.view.results.graphics.viewport_geometry import interpolationWeights
        try:
            ids, weights = interpolationWeights(dataset, cellId, picker.GetPickPosition())
        except Exception:   # noqa: BLE001 - fall back to the nearest node
            ids, weights = [], []
        if ids and all(0 <= i < array.GetNumberOfTuples() for i in ids):
            n = array.GetNumberOfComponents()
            return tuple(sum(w * array.GetComponent(i, c) for i, w in zip(ids, weights))
                         for c in range(n))
    ident = picker.GetPointId()
    if 0 <= ident < array.GetNumberOfTuples():
        return tuple(array.GetTuple(ident))
    return None


def probeAt(renderer, x, y, picker=None) -> Optional[ProbeResult]:
    """Pick the 3D prop under display position (x, y) (VTK origin: lower left)."""
    picker = picker or vtkCellPicker()
    if not _pickResultsFirst(picker, renderer, x, y) and not picker.Pick(int(x), int(y), 0, renderer):
        return None
    actor = picker.GetActor()
    if actor is None:
        return None
    arrayName, comps, value, where = _fieldAt(actor, picker)
    return ProbeResult(actor=actor, name=actor.GetObjectName() or '',
                       position=tuple(picker.GetPickPosition()), arrayName=arrayName,
                       components=comps, value=value, where=where,
                       cellId=picker.GetCellId(), dataset=picker.GetDataSet())


def allFieldsAt(result) -> list:
    """VIEW-12: every point and cell field at a probe result (point fields
    interpolated with the picked cell's weights)."""
    from foamflow.view.results.graphics import viewport_geometry
    if result is None:
        return []
    if result.fields is None:
        result.fields = viewport_geometry.fieldsAtPosition(result.dataset, result.cellId,
                                                           result.position)
        result.fields.sort(key=lambda row: row.name != result.arrayName)    # RG-66: the field on screen first
    return result.fields


class _ToolStyle(vtkInteractorStyleTrackballCamera):
    """Base: trackball camera that routes Esc to ``onEscape``.

    VTK runs a style's default handler only while no observer is registered
    for that event, so every observed event calls the default by hand.
    """
    def __init__(self, onEscape=None):
        super().__init__()
        self._onEscape = onEscape
        self.AddObserver(vtkCommand.KeyPressEvent, self._keyPress)

    def _keyPress(self, obj, event):
        if self.GetInteractor().GetKeySym() == 'Escape':
            if self._onEscape is not None:
                self._onEscape()
            return
        self.OnKeyPress()


class SelectStyle(_ToolStyle):
    """Select and pan: left-drag pans, a left click (no movement) selects the actor."""
    def __init__(self, onPicked=None, onEscape=None):
        super().__init__(onEscape)
        self._onPicked = onPicked
        self._pressPos = None
        self._picker = vtkPropPicker()
        self.AddObserver(vtkCommand.LeftButtonPressEvent, self._press, 10.0)
        self.AddObserver(vtkCommand.LeftButtonReleaseEvent, self._release, 10.0)
        self.AddObserver(vtkCommand.MouseMoveEvent, self._move)

    def _press(self, obj, event):
        iren = self.GetInteractor()
        self._pressPos = tuple(iren.GetEventPosition())
        iren.SetShiftKey(1)         # the stock handler pans on Shift+left
        self.OnLeftButtonDown()

    def _release(self, obj, event):
        iren = self.GetInteractor()
        pos = tuple(iren.GetEventPosition())
        self.OnLeftButtonUp()
        if pos == self._pressPos and self._onPicked is not None:
            x, y = pos
            renderer = iren.FindPokedRenderer(x, y)
            actor = None
            if renderer is not None:
                self._picker.PickProp(x, y, renderer)
                actor = self._picker.GetActor()
            self._onPicked(actor, bool(iren.GetControlKey()))
        self._pressPos = None

    def _move(self, obj, event):
        self.OnMouseMove()


class ProbeStyle(_ToolStyle):
    """Probe: moving the pointer reads the field value under it; the camera keeps
    the stock trackball mapping.  VIEW-12: a left click (no drag) calls
    ``onClick(x, y)``, which lists every field at that point."""
    def __init__(self, onProbe=None, onEscape=None, onClick=None):
        super().__init__(onEscape)
        self._onProbe = onProbe
        self._onClick = onClick
        self._pressPos = None
        self.AddObserver(vtkCommand.MouseMoveEvent, self._move)
        self.AddObserver(vtkCommand.LeaveEvent, self._leave)
        if onClick is not None:
            self.AddObserver(vtkCommand.LeftButtonPressEvent, self._press, 10.0)
            self.AddObserver(vtkCommand.LeftButtonReleaseEvent, self._release, 10.0)

    def _press(self, obj, event):
        self._pressPos = tuple(self.GetInteractor().GetEventPosition())
        self.OnLeftButtonDown()

    def _release(self, obj, event):
        pos = tuple(self.GetInteractor().GetEventPosition())
        self.OnLeftButtonUp()
        start, self._pressPos = self._pressPos, None
        if start is not None and abs(pos[0] - start[0]) <= 3 and abs(pos[1] - start[1]) <= 3:
            self._onClick(*pos)

    def _move(self, obj, event):
        self.OnMouseMove()
        if self._onProbe is not None:
            x, y = self.GetInteractor().GetEventPosition()
            self._onProbe(x, y)

    def _leave(self, obj, event):
        if self._onProbe is not None:
            self._onProbe(None, None)


def _chromeColor(key, fallback):
    try:
        from foamflow.view.theming import themeManager
        if themeManager.tokens() is not None:
            return themeManager.colorHex(key)
    except Exception:
        logger.debug('_chromeColor: ignored', exc_info=True)
    return fallback


class PickToolController(QObject):
    """Owns the select / probe modes of one RenderingWidget.

    ``view`` needs ``interactor()``, ``renderer()`` and optionally an
    ``actorPicked(actor, bool)`` signal.  ``rulerButton`` is the checkable ruler
    toggle: the ruler and the pick modes are mutually exclusive in both directions.
    """
    modeChanged = Signal(object)     # 'select' | 'probe' | None
    probed = Signal(object)          # ProbeResult | None
    readoutChanged = Signal(str)     # '' when there is nothing to show
    probeClicked = Signal(object)    # VIEW-12: ProbeResult with .fields, or None

    def __init__(self, view, rulerButton=None, readoutParent=None, parent=None):
        super().__init__(parent)
        self._view = view
        self._ruler = rulerButton
        self._mode = None
        self._previousStyle = None
        self._style = None
        self._picker = vtkCellPicker()
        self._last = None
        self._label = None
        self._lastPos = None            # display (x, y) of the shown readout
        self._time = None               # the TimeController whose timeApplied re-probes
        self.onEnter = None             # P4 vpa: ends a viewport tool before a pick mode
        self.showValuesTable = readoutParent is not None
        self._valuesDialog = None
        if readoutParent is not None:
            self._label = self._makeLabel(readoutParent)
        if self._ruler is not None:
            self._ruler.toggled.connect(self._rulerToggled)
        self._watchTime(parent)

    # -- public API -------------------------------------------------------
    def mode(self):
        return self._mode

    def lastProbe(self):
        return self._last

    def readoutLabel(self):
        return self._label

    def style(self):
        return self._style

    def setMode(self, mode):
        if mode not in PICK_MODES:
            mode = None
        if mode == self._mode:
            return
        if mode is None:
            self._leave()
            return
        if self._ruler is not None and self._ruler.isChecked():
            self._ruler.setChecked(False)
        if self._mode is None and self.onEnter is not None:
            self.onEnter()              # a viewport tool gives the camera style back first
        iren = self._view.interactor()
        if self._mode is None:
            self._previousStyle = iren.GetInteractorStyle()
        if mode == MODE_SELECT:
            style = SelectStyle(self._picked, self.exitMode)
        else:
            style = ProbeStyle(self._probeMoved, self.exitMode, self.probeClickAt)
        self._style = style
        self._clearReadout()
        self._mode = mode
        iren.SetInteractorStyle(style)
        self.modeChanged.emit(mode)

    def exitMode(self):
        self.setMode(None)

    def probeAtDisplay(self, x, y):
        """Probe at a display position (also what mouse moves call)."""
        iren = self._view.interactor()
        renderer = iren.FindPokedRenderer(int(x), int(y)) or self._view.renderer()
        result = probeAt(renderer, x, y, self._picker)
        self._setResult(result, x, y)
        self._lastPos = (x, y) if result is not None else None
        return result

    def probeClickAt(self, x, y):
        """VIEW-12: a probe click lists every field at the point."""
        result = self.probeAtDisplay(x, y)
        if result is not None:
            allFieldsAt(result)
        self.probeClicked.emit(result)
        if self.showValuesTable:
            self._showValues(result)
        return result

    def valuesDialog(self):
        return self._valuesDialog

    def _showValues(self, result):
        from foamflow.view.results.graphics.viewport_dialogs import FieldValuesDialog
        if self._valuesDialog is None:
            parent = self._label.window() if self._label is not None else None
            self._valuesDialog = FieldValuesDialog(parent)
        if result is None:
            header = 'Nothing under the pointer'
            rows = []
        else:
            x, y, z = plainPosition(result)
            header = 'x %.6g   y %.6g   z %.6g   (cell %d)' % (x, y, z, result.cellId)
            rows = result.fields or []
        self._valuesDialog.setValues(header, rows)
        self._valuesDialog.show()
        self._valuesDialog.raise_()

    def reprobe(self):
        """VT-06: read the probe again where it stands (the field changed under it).

        A time change swaps the data under a still cursor; without this the
        readout kept the previous time's value.  No-op outside probe mode or
        with no readout shown."""
        if self._mode != MODE_PROBE or self._lastPos is None:
            return None
        return self.probeAtDisplay(*self._lastPos)

    def _watchTime(self, owner):
        """Re-probe after each applied time of ``owner``'s TimeController."""
        changed = getattr(owner, 'timeControllerChanged', None)
        if changed is None:
            return
        changed.connect(self._bindTime)
        self._bindTime(getattr(owner, '_timeController', None))

    def _bindTime(self, controller):
        old, self._time = self._time, controller
        if old is not None:
            try:
                old.timeApplied.disconnect(self._onTimeApplied)
            except (RuntimeError, TypeError):
                pass
        if controller is not None:
            controller.timeApplied.connect(self._onTimeApplied)

    def _onTimeApplied(self, _timeValue=None):
        from PySide6.QtCore import QTimer
        QTimer.singleShot(0, self, self.reprobe)   # after the scene's refresh

    # -- internals --------------------------------------------------------
    def _leave(self):
        iren = self._view.interactor()
        previous = self._previousStyle
        self._previousStyle = None
        self._style = None
        self._mode = None
        if previous is not None:
            iren.SetInteractorStyle(previous)
        self._clearReadout()
        self.modeChanged.emit(None)

    def _rulerToggled(self, checked):
        if checked and self._mode is not None:
            self.exitMode()

    def _picked(self, actor, ctrl):
        signal = getattr(self._view, 'actorPicked', None)
        if signal is not None:
            signal.emit(actor, ctrl)

    def _probeMoved(self, x, y):
        if x is None:
            self._clearReadout()
            return
        self.probeAtDisplay(x, y)

    def _setResult(self, result, x, y):
        self._last = result
        self.probed.emit(result)
        text = result.text() if result is not None else ''
        self.readoutChanged.emit(text)
        label = self._label
        if label is None:
            return
        if not text:
            label.hide()
            return
        label.setText(text)
        label.adjustSize()
        parent = label.parentWidget()
        ratio = parent.devicePixelRatioF() if parent is not None else 1.0
        height = parent.height() if parent is not None else 0
        label.move(int(x / ratio) + 16, int(height - y / ratio) + 14)
        label.raise_()
        label.show()

    def _clearReadout(self):
        self._last = None
        self._lastPos = None
        self.probed.emit(None)
        self.readoutChanged.emit('')
        if self._label is not None:
            self._label.hide()

    @staticmethod
    def _makeLabel(parent):
        from PySide6.QtWidgets import QLabel
        label = QLabel(parent)
        label.setObjectName('results.probeReadout')
        label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        label.setStyleSheet(
            'QLabel#results\\.probeReadout{padding:5px 9px;border-radius:7px;'
            'font-family:Consolas,monospace;font-size:11px;'
            'background:%s;border:1px solid %s;color:%s;}' % (
                _chromeColor('bg.elevated', 'palette(window)'),
                _chromeColor('border', 'palette(mid)'),
                _chromeColor('text.primary', 'palette(window-text)')))
        label.hide()
        return label


def _pickResultsFirst(picker, renderer, x, y) -> bool:
    """A5A-P2: pick with the Setup MeshModel actors made unpickable, so a
    Results graphic inside the domain wins over the boundary faces in front of
    it (they carry the Setup fields, p = 0).  False when nothing else is there:
    the caller then picks the mesh as before."""
    try:
        from foamflow.app import app          # the Setup MeshModel (no shell-view import)
        infos = (getattr(app.meshModel(), '_actorInfos', None) or {}) if app.meshModelLoaded() else {}
        mesh = [a for info in infos.values() for a in (info.face, info.feature)
                if a is not None and a.GetPickable()]
    except Exception:
        mesh = []
    if not mesh:
        return False
    for actor in mesh:
        actor.PickableOff()
    try:
        return bool(picker.Pick(int(x), int(y), 0, renderer)) and picker.GetActor() is not None
    finally:
        for actor in mesh:
            actor.PickableOn()


def plainPosition(result) -> tuple:
    """The probed point with round-off as 0 (RG-66: z read -5.975e-10 on a plane at z = 0)."""
    try:
        b = result.dataset.GetBounds()
        size = max(b[1] - b[0], b[3] - b[2], b[5] - b[4])
    except (AttributeError, TypeError):
        size = 0.0
    size = max(size, *(abs(v) for v in result.position))
    return tuple(0.0 if abs(v) < 1e-7 * size else v for v in result.position)
