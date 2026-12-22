#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""WP-38: the small range / levels / colour-map pop-up opened by a click on the
colour legend (mockup ``showLegendEdit``).

There is no second colour-map implementation here (I-03).  Every control writes
the same ``Graphic`` attributes the existing ``ColormapDialog`` writes on OK
(``colorScheme``, ``numberOfLevels``, ``useCustomRange``, ``customRangeMin``,
``customRangeMax``) and persists through ``Graphic.notifyReportUpdated``, which
is what the dialog calls.  "Edit colormap..." runs the existing dialog callback.
"""
import asyncio
import logging
from typing import Callable

from PySide6.QtCore import Qt
from PySide6.QtGui import QDoubleValidator
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFormLayout, QFrame, QHBoxLayout, QLabel,
                               QLineEdit, QPushButton, QSpinBox, QVBoxLayout, QWidget)

from foamflow.base.graphic.color_scheme import ColormapScheme, colormapName
from foamflow.base.graphic.graphic import Graphic
from foamflow.view.results.graphics import colormap_range_modes as RM
from foamflow.view.results.graphics import legend_units
from foamflow.view.results.graphics import results_notice

logger = logging.getLogger(__name__)

MAX_LEVELS = 256   # the same bound ColormapDialog validates


def persistGraphic(graphic: Graphic):
    """Persist like the dialog does (``await graphic.notifyReportUpdated()``).

    Without a running event loop (unit tests, shutdown) nothing is scheduled.
    """
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        try:
            loop = asyncio.get_event_loop_policy().get_event_loop()
        except Exception:
            return None
        if not loop.is_running():
            return None
    return loop.create_task(_gfx.apply(graphic))   # S6A S6-3: results.graphic_edit.apply


class LegendPopup(QFrame):
    """Pop-up editor for one graphic's colour legend."""

    def __init__(self, graphic: Graphic, openColormapDialog: Callable[[], None],
                 parent=None, persist: Callable[[Graphic], object] = persistGraphic, **extra):
        super().__init__(parent, Qt.WindowType.Popup)
        self.setObjectName('results.legendPopup')
        self._graphic = graphic
        self._openDialog = openColormapDialog
        self._persist = persist

        layout = QVBoxLayout(self)
        title = QLabel(self.tr('Colour legend') + ' · ' + str(graphic.fieldDisplayName))
        title.setObjectName('results.legendPopup.title')
        self._badge = QLabel()
        self._badge.setObjectName('results.legendPopup.rangeBadge')
        head = QHBoxLayout()
        head.addWidget(title, 1)
        head.addWidget(self._badge)
        layout.addLayout(head)
        self._title = title
        # WP-J: Field and Show (mockup showLegendEdit).  ``fields`` returns the
        # (label, field, component) choices; ``applyField`` re-reads the results
        # the way GraphicDialog does on OK; ``legendToggle`` is the canvas's own
        # checkable "Legends" button (``GraphicView._legendButton``).
        self._fieldChoices = extra.get('fields', availableFieldChoices)
        self._applyField = extra.get('applyField', self._applyFieldChange)
        self._fieldUndo = None     # T3-33: the field state before the last change
        self._legendToggle = extra.get('legendToggle', getattr(parent, '_legendButton', None))

        form = QFormLayout()
        layout.addLayout(form)

        self._field = QComboBox()
        self._field.setObjectName('results.legendPopup.field')
        self._fillFields()
        form.addRow(self.tr('Field'), self._field)

        self._scheme = QComboBox()
        self._scheme.setObjectName('results.legendPopup.colorScheme')
        for scheme in ColormapScheme:
            self._scheme.addItem(colormapName[scheme], scheme)
        self._scheme.setCurrentIndex(max(0, self._scheme.findData(graphic.colorScheme)))
        form.addRow(self.tr('Colour scale'), self._scheme)

        self._levels = QSpinBox()
        self._levels.setObjectName('results.legendPopup.levels')
        self._levels.setRange(1, MAX_LEVELS)
        self._levels.setValue(int(graphic.numberOfLevels))
        form.addRow(self.tr('Levels'), self._levels)

        # PKG-10: the four ParaView choices, the same words as the dialog and the editor.
        # ``_auto`` stays as the hidden "not custom" flag of the old API.
        self._auto = QCheckBox(self.tr('Auto'), self)
        self._auto.setObjectName('results.legendPopup.autoRange')
        self._auto.setChecked(not graphic.useCustomRange)
        self._auto.setVisible(False)
        self._mode = QComboBox()
        self._mode.setObjectName('results.legendPopup.rangeMode')
        for mode, label, tip in RM.MODES:
            self._mode.addItem(self.tr(label), mode)
            self._mode.setItemData(self._mode.count() - 1, self.tr(tip),
                                   Qt.ItemDataRole.ToolTipRole)
        self._mode.setCurrentIndex(max(0, self._mode.findData(RM.rangeMode(graphic))))
        form.addRow(self.tr('Range'), self._mode)

        self._min = QLineEdit()
        self._min.setObjectName('results.legendPopup.rangeMin')
        self._max = QLineEdit()
        self._max.setObjectName('results.legendPopup.rangeMax')
        for edit in (self._min, self._max):
            edit.setValidator(QDoubleValidator())
        if graphic.useCustomRange:
            self._min.setText(str(graphic.customRangeMin))
            self._max.setText(str(graphic.customRangeMax))
        else:
            shownMin, shownMax = legend_units.shownRange(graphic, graphic.rangeMin, graphic.rangeMax)
            self._min.setText(f'{shownMin:g}')     # GH U-2: the shown unit
            self._max.setText(f'{shownMax:g}')
        pair = QWidget()
        pairLayout = QHBoxLayout(pair)
        pairLayout.setContentsMargins(0, 0, 0, 0)
        pairLayout.setSpacing(4)
        pairLayout.addWidget(self._min)
        pairLayout.addWidget(self._max)
        form.addRow(self.tr('Min · Max'), pair)
        self._min.setToolTip(self.tr('Type a value to use a custom range.'))
        self._max.setToolTip(self.tr('Type a value to use a custom range.'))

        self._show = QCheckBox(self.tr('Legend on the model'))
        self._show.setObjectName('results.legendPopup.show')
        toggle = self._legendToggle
        if toggle is not None and hasattr(toggle, 'setChecked'):
            self._show.setChecked(bool(toggle.isChecked()))
        else:
            self._show.setChecked(True)
            self._show.setEnabled(False)
        form.addRow(self.tr('Show'), self._show)

        self._lock = QPushButton()
        self._lock.setObjectName('results.legendPopup.lockRange')
        self._lock.setToolTip(self.tr(RM.LOCK_TIP))
        layout.addWidget(self._lock)
        self._refreshLock()
        self._syncMode()

        self._edit = QPushButton(self.tr('Edit colour map…'))
        self._edit.setObjectName('results.legendPopup.editColormap')
        layout.addWidget(self._edit)

        self._field.activated.connect(self._fieldPicked)
        self._show.toggled.connect(self.setLegendShown)
        self._scheme.activated.connect(self._schemePicked)
        self._levels.editingFinished.connect(lambda: self.setLevels(self._levels.value()))
        self._auto.toggled.connect(self.setAutoRange)
        self._mode.activated.connect(self._modePicked)
        self._lock.clicked.connect(self.toggleLock)
        self._min.textEdited.connect(self._typed)
        self._max.textEdited.connect(self._typed)
        self._min.editingFinished.connect(self._rangeEdited)
        self._max.editingFinished.connect(self._rangeEdited)
        self._edit.clicked.connect(self._editClicked)

    # ---- setters: what the controls call; also the test surface -------------
    def setField(self, field, component=None) -> bool:
        """Colour by another field, exactly as GraphicDialog's OK does: the
        field (and a vector's component) change, the custom range is dropped,
        the display name follows, then the results are re-read and persisted."""
        graphic = self._graphic
        if field is None or not hasattr(graphic, 'field'):
            return False
        previous = fieldState(graphic)
        changed = False
        if graphic.field != field:
            graphic.field = field
            changed = True
        if component is not None and graphic.fieldComponent != component:
            graphic.fieldComponent = component
            changed = True
        if not changed:
            return False
        self._fieldUndo = previous
        graphic.useCustomRange = False
        graphic.fieldDisplayName = graphic.getDefaultFieldDisplayName()
        self._title.setText(self.tr('Colour legend') + ' · ' + str(graphic.fieldDisplayName))
        self._syncMode()
        index = self._findField(field, component)
        if index >= 0 and self._field.currentIndex() != index:
            self._field.setCurrentIndex(index)
        self._applyField(graphic)
        return True

    def _applyFieldChange(self, graphic):
        return applyFieldChange(graphic, self._fieldUndo, self._fieldFailed)

    def _fieldFailed(self, graphic, text):
        """T3-33: the graphic is back on its old field; so are these controls."""
        try:
            self._title.setText(self.tr('Colour legend') + ' · ' + str(graphic.fieldDisplayName))
            index = self._findField(graphic.field, getattr(graphic, 'fieldComponent', None))
            if index >= 0 and self._field.currentIndex() != index:
                self._field.blockSignals(True)
                self._field.setCurrentIndex(index)
                self._field.blockSignals(False)
            self._syncMode()
        except RuntimeError:     # the pop-up is already gone
            logger.debug('Legend: pop-up closed before the field failed', exc_info=True)
        results_notice.tell(text, self)

    def setLegendShown(self, shown: bool) -> bool:
        """Drive the canvas's own Legends toggle (GraphicView.setLegendsVisible)."""
        toggle = self._legendToggle
        if toggle is None or not hasattr(toggle, 'setChecked'):
            return False
        if self._show.isChecked() != bool(shown):
            self._show.blockSignals(True)
            self._show.setChecked(bool(shown))
            self._show.blockSignals(False)
        if toggle.isChecked() != bool(shown):
            toggle.setChecked(bool(shown))
        return True

    def setColorScheme(self, scheme: ColormapScheme):
        self._graphic.colorScheme = scheme
        self._graphic.useCustomColorScheme = False
        index = self._scheme.findData(scheme)
        if index >= 0 and self._scheme.currentIndex() != index:
            self._scheme.setCurrentIndex(index)
        self._persist(self._graphic)

    def setLevels(self, levels: int):
        levels = int(levels)
        if not 1 <= levels <= MAX_LEVELS:
            return False
        self._graphic.numberOfLevels = levels
        if self._levels.value() != levels:
            self._levels.setValue(levels)
        self._persist(self._graphic)
        return True

    def setAutoRange(self, auto: bool):
        """Auto leaves a custom range (back to this time step); not auto is Custom."""
        if auto:
            if RM.rangeMode(self._graphic) == RM.CUSTOM:
                return self.setRangeMode(RM.TIME)
            self._syncMode()
            return None
        return self.setRangeMode(RM.CUSTOM)

    def setRangeMode(self, mode: str):
        """One of ``colormap_range_modes.MODES``; the state the dialog writes too."""
        graphic = self._graphic
        typed = RM.typedRangeValid(self._min.text(), self._max.text())
        if mode == RM.CUSTOM and typed is not None:
            RM.setRangeMode(graphic, mode, *typed)
        else:
            RM.setRangeMode(graphic, mode)
        if mode == RM.VISIBLE:
            try:
                graphic.rangeMin, graphic.rangeMax = graphic.getValueRange(
                    graphic.useNodeValues, True)
            except Exception:                                  # noqa: BLE001 - no data yet
                logger.debug('Legend: visible range unavailable', exc_info=True)
        self._syncMode()
        self._persist(graphic)
        return mode

    def toggleLock(self, *_):
        """Lock the range now in force for every time step, or release it."""
        graphic = self._graphic
        if RM.isLocked(graphic):
            RM.unlockRange(graphic)
        elif RM.lockCurrentRange(graphic) is None:
            return False
        self._refreshLock()
        self._syncMode()
        self._persist(graphic)
        return True

    def setRange(self, low: float, high: float) -> bool:
        """Custom range; rejected (False) unless both are numbers and low < high."""
        typed = RM.typedRangeValid(low, high)
        if typed is None:
            return False
        low, high = typed
        RM.setRangeMode(self._graphic, RM.CUSTOM, low, high)
        self._min.setText(f'{low:g}')
        self._max.setText(f'{high:g}')
        self._syncMode()
        self._persist(self._graphic)
        return True

    # ---- internals ----------------------------------------------------------
    def _syncMode(self):
        """The mode box, the hidden auto flag and the badge follow the graphic."""
        mode = RM.rangeMode(self._graphic)
        index = self._mode.findData(mode)
        if index >= 0 and self._mode.currentIndex() != index:
            self._mode.blockSignals(True)
            self._mode.setCurrentIndex(index)
            self._mode.blockSignals(False)
        self._auto.blockSignals(True)
        self._auto.setChecked(mode != RM.CUSTOM)
        self._auto.blockSignals(False)
        badge = RM.badgeText(self._graphic)
        self._badge.setText(self.tr(badge))
        self._badge.setVisible(badge != 'auto')   # GH RT T4 (owner): no "auto" badge
        self._badge.setToolTip(self.tr('Locked and fixed ranges stay the same at every time step.'))
        if hasattr(self, '_lock'):
            self._refreshLock()   # RG-208: a custom range has nothing to lock

    def _refreshLock(self):
        self._lock.setText(self.tr(RM.UNLOCK_TEXT if RM.isLocked(self._graphic)
                                   else RM.LOCK_TEXT))
        usable = RM.canLock(self._graphic)   # RG-208
        self._lock.setEnabled(usable)
        self._lock.setToolTip(self.tr(RM.LOCK_TIP if usable else RM.LOCK_CUSTOM_TIP))

    def _modePicked(self, _index=0):
        mode = self._mode.currentData()
        if mode is not None:
            self.setRangeMode(mode)

    def _typed(self, _text=''):
        """Typing Min or Max is a custom range: show it at once, no un-ticking first."""
        index = self._mode.findData(RM.CUSTOM)
        if self._mode.currentIndex() != index:
            self._mode.blockSignals(True)
            self._mode.setCurrentIndex(index)
            self._mode.blockSignals(False)

    def _fillFields(self):
        graphic = self._graphic
        current = getattr(graphic, 'field', None)
        try:
            choices = list(self._fieldChoices()) if current is not None else []
        except Exception:
            logger.debug('Legend: field list unavailable', exc_info=True)
            choices = []
        for label, field, component in choices:
            self._field.addItem(label, (field, component))
        index = self._findField(current, getattr(graphic, 'fieldComponent', None))
        if index < 0 and current is not None:
            self._field.insertItem(0, str(getattr(graphic, 'fieldDisplayName', current)),
                                   (current, getattr(graphic, 'fieldComponent', None)))
            index = 0
        self._field.setCurrentIndex(index)
        self._field.setEnabled(self._field.count() > 1)

    def _findField(self, field, component):
        for i in range(self._field.count()):
            f, c = self._field.itemData(i)
            if f == field and (c is None or c == component):
                return i
        return -1

    def _fieldPicked(self, _index=0):
        data = self._field.currentData()
        if data is not None:
            self.setField(*data)

    def _schemePicked(self, _index=0):
        scheme = self._scheme.currentData()
        if scheme is not None:
            self.setColorScheme(scheme)

    def _rangeEdited(self):
        if self._mode.currentData() != RM.CUSTOM:
            return
        if not self.setRange(self._min.text(), self._max.text()):
            logger.debug('Legend range rejected: %r..%r', self._min.text(), self._max.text())
            self._syncMode()      # half-typed or reversed: the box falls back to the real mode

    def _editClicked(self):
        self.close()
        self._openDialog()


# ---- WP-J: the Field row's choices and its re-read ----------------------------
def availableFieldChoices():
    """(label, field, component) for every colour-by field GraphicDialog offers
    (``getAvailableFields(includeCoordinate=True)``); a vector field once per
    component, labelled like ``Graphic.getDefaultFieldDisplayName``."""
    from foamflow.base.constants import FieldType, VectorComponent
    from foamflow.base.field import VECTOR_COMPONENT_TEXTS
    from foamflow.base.graphic.graphic_fields import graphicFields
    out = []
    for field in graphicFields(includeCoordinate=True):
        if field.type == FieldType.VECTOR:
            for component in VectorComponent:
                if component in VECTOR_COMPONENT_TEXTS:
                    out.append((f'{field.text} ({VECTOR_COMPONENT_TEXTS[component]})',
                                field, component))
        else:
            out.append((field.text, field, None))
    return out


#: what a legend field change alters (T3-33 puts it back when the field fails)
FIELD_STATE = ('field', 'fieldComponent', 'useCustomRange', 'fieldDisplayName')


def fieldState(graphic) -> dict:
    return {name: getattr(graphic, name) for name in FIELD_STATE if hasattr(graphic, name)}


async def refreshGraphicField(graphic: Graphic, previous=None, failed=None) -> bool:
    """What GraphicDialog's OK does after a field change: compute a collateral
    field first, refresh the reader, rebuild the mesh data, recompute the range,
    then ``notifyReportUpdated`` (persist + redraw).

    T3-33: when the collateral field cannot be calculated, ``previous`` (a
    ``fieldState``) is put back, so the legend title, the graphic field and the
    custom range stay as they were, and the user is told (``failed(graphic,
    text)``, else a status-bar notice)."""
    from foamflow.base.field import CollateralField
    from foamflow.openfoam.openfoam_reader import OpenFOAMReader
    if isinstance(graphic.field, CollateralField):
        from foamflow.core_utils.collateral_fields import calculateCollateralField
        name = str(getattr(graphic, 'fieldDisplayName', '') or graphic.field)
        try:
            rc = await calculateCollateralField([graphic.field], [graphic.time])
        except asyncio.CancelledError:
            raise
        except Exception:   # noqa: BLE001 - told to the user below
            logger.warning('Legend: collateral field %s not calculated', graphic.field,
                           exc_info=True)
            rc = None
        if rc != 0:
            logger.warning('Legend: collateral field %s not calculated (rc=%s)',
                           graphic.field, rc)
            for key, value in (previous or {}).items():
                setattr(graphic, key, value)
            text = f'{name} could not be calculated. The legend is unchanged.'
            if failed is not None:
                failed(graphic, text)
            else:
                results_notice.tell(text)
            return False
    async with OpenFOAMReader() as reader:
        await reader.refresh()
    await graphic.updatePolyMesh()
    graphic.rangeMin, graphic.rangeMax = graphic.getValueRange(
        graphic.useNodeValues, graphic.relevantScaffoldsOnly)
    await _gfx.apply(graphic)   # S6A S6-3: results.graphic_edit.apply
    return True


def applyFieldChange(graphic: Graphic, previous=None, failed=None):
    """Schedule :func:`refreshGraphicField` on the running loop (None without one)."""
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        try:
            loop = asyncio.get_event_loop_policy().get_event_loop()
        except Exception:
            return None
        if not loop.is_running():
            return None
    return loop.create_task(refreshGraphicField(graphic, previous, failed))


# ---- P4 cmap: Reverse (CMAP-02) and Rescale to visible data (CMAP-04) --------
# End-of-file seam: the two quick controls sit above "Edit colour map…"; they
# write the same renderOptions key / custom range the ColormapDialog writes.
_p4LegendInit = LegendPopup.__init__


def _legendInitP4(self, graphic, openColormapDialog, parent=None,
                  persist=persistGraphic, **extra):
    _p4LegendInit(self, graphic, openColormapDialog, parent, persist, **extra)
    from foamflow.base.render import colormap_options as O
    self._reverse = QCheckBox(self.tr('Reverse colours'))
    self._reverse.setObjectName('results.legendPopup.reverse')
    self._reverse.setChecked(O.getBool(graphic.renderOptions, O.REVERSE))
    self._reverse.toggled.connect(self.setReversed)
    self._rescaleVisible = QPushButton(self.tr('Rescale to visible data'))
    self._rescaleVisible.setObjectName('results.legendPopup.rescaleVisible')
    self._rescaleVisible.clicked.connect(self.rescaleToVisible)
    layout = self.layout()
    at = layout.indexOf(self._edit)
    layout.insertWidget(at, self._rescaleVisible)
    layout.insertWidget(at, self._reverse)


def _setReversed(self, on: bool):
    from foamflow.base.render import colormap_options as O
    options = self._graphic.renderOptions
    if on:
        options[O.REVERSE] = 'true'
    else:
        options.pop(O.REVERSE, None)
    if self._reverse.isChecked() != bool(on):
        self._reverse.blockSignals(True)
        self._reverse.setChecked(bool(on))
        self._reverse.blockSignals(False)
    self._persist(self._graphic)
    return True


def _rescaleToVisible(self):
    """The custom range becomes what the visible surfaces of this graphic
    draw now (None when nothing is drawn)."""
    from foamflow.view.results.graphics.colormap_extras import findGraphicView
    from foamflow.view.results.graphics.colormap_view_hooks import visibleRangeOf
    view = self._extraView if getattr(self, '_extraView', None) is not None \
        else findGraphicView(self.parent())
    rng = visibleRangeOf(view, self._graphic) if view is not None else None
    if rng is None:
        return None
    lo, hi = rng
    if not lo < hi:
        hi = lo + (abs(lo) * 1e-6 or 1e-6)
    return (lo, hi) if self.setRange(lo, hi) else None


LegendPopup.__init__ = _legendInitP4
LegendPopup.setReversed = _setReversed
LegendPopup.rescaleToVisible = _rescaleToVisible


# S6A (S6-3): the pop-up and the field refresh persist through the command layer
# (results.graphic_edit.apply, foamflow/commands/results_graphics).
from foamflow.commands.results_graphics import client as _gfx  # noqa: E402
