#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Shared layout pieces for the boundary-condition dialogs (GW.6, 2026-12-07).

The widget audit decisions (out_D2) give every BC dialog one pattern:
- expert settings sit in ONE closed "Advanced" section at the end, above
  OK / Cancel; it opens by itself when it holds a value that differs from
  the v13 default (so a set value is never out of sight);
- a vector is one "x y z" row;
- hints are one muted line under the field they explain;
- a fan curve row shows its status ("not set" / "n points") beside a
  secondary Show/Edit button.

These helpers only MOVE existing controls into containers: objectNames,
fields, load / save paths and the operations stay as they are.  Visibility
here is presentation only; the save path never reads it.
"""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QWidget, QHBoxLayout, QFormLayout, QLabel, QVBoxLayout,
                               QLayout, QSizePolicy)

from foamflow.view.widgets.collapsible_group import CollapsibleGroup
from foamflow.view.theming import status_colors


class AdvancedSection(CollapsibleGroup):
    """The closed 'Advanced' disclosure group of a BC dialog.

    `form()` is a QFormLayout inside the body; `addWidget()` appends a whole
    widget (a group, a sub-panel).  `openIf(flag)` opens the section when
    `flag` is true (a value differs from the v13 default) and leaves it as
    the person set it otherwise.
    """

    def __init__(self, parent=None, objectName='advancedSection', title=None):
        super().__init__(title or 'Advanced', objectName, parent)
        self._inner = QWidget(self.body())
        self._inner.setObjectName(f'{objectName}_inner')
        self._vbox = QVBoxLayout(self._inner)
        self._vbox.setContentsMargins(0, 0, 0, 0)
        self._form = QFormLayout()
        self._form.setContentsMargins(0, 0, 0, 0); self._form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)  # long labels wrap like the other BC forms
        self._vbox.addLayout(self._form)
        self.setBodyWidget(self._inner)

    def form(self) -> QFormLayout:
        return self._form

    def addWidget(self, widget: QWidget):
        self._vbox.addWidget(widget)
        return widget

    def addRow(self, label, field):
        self._form.addRow(label, field)

    def openIf(self, flag: bool):
        if flag:
            self.setCollapsed(False)


def xyzRow(*fields, parent=None, unit=None) -> QWidget:
    """Put the given x / y / z editors on one row (they keep their objectNames)."""
    w = QWidget(parent)
    lay = QHBoxLayout(w)
    lay.setContentsMargins(0, 0, 0, 0)
    for f in fields:
        if f is None:
            continue
        f.setParent(w)
        f.setVisible(True)
        f.setMinimumWidth(50)
        f.setSizePolicy(QSizePolicy.Policy.Expanding, f.sizePolicy().verticalPolicy())
        lay.addWidget(f, 1)
    if unit:
        lay.addWidget(QLabel(unit, w))
    return w


def unitRow(field, unit, parent=None) -> QWidget:
    """`field` followed by its unit (the family's 'unit after the field' style)."""
    w = QWidget(parent)
    lay = QHBoxLayout(w)
    lay.setContentsMargins(0, 0, 0, 0)
    field.setParent(w)
    field.setVisible(True)
    lay.addWidget(field, 1)
    u = QLabel(unit, w)
    u.setObjectName(f'{field.objectName()}_unit' if field.objectName() else '')
    lay.addWidget(u)
    return w


def mutedHint(text, parent=None, objectName=None) -> QLabel:
    """One muted, word-wrapped hint line (follows the live theme)."""
    from .bc_dialog_base import themedStyle
    lbl = QLabel(text, parent)
    lbl.setWordWrap(True)
    lbl.setTextFormat(Qt.TextFormat.PlainText)
    if objectName:
        lbl.setObjectName(objectName)
    themedStyle(lbl, lambda: f'color: {status_colors.muted()};')
    return lbl


def curveStatusText(points) -> str:
    """'not set' or 'n points' for a fan (P-Q) curve status label."""
    try:
        n = len(points) if points is not None else 0
    except TypeError:
        n = 0
    if n <= 0:
        return 'not set'
    return f'{n} point' + ('' if n == 1 else 's')


def takeFromLayout(layout: QLayout, widget: QWidget):
    """Remove `widget` (or the form row holding it) from `layout` without deleting it."""
    if isinstance(layout, QFormLayout):
        row, _role = layout.getWidgetPosition(widget)
        if row >= 0:
            label = layout.itemAt(row, QFormLayout.ItemRole.LabelRole)
            lw = label.widget() if label is not None else None
            layout.takeRow(row)
            return lw
    layout.removeWidget(widget)
    return None


def hideOrShow(visible: bool, *widgets):
    """Show or hide a set of controls (and the form labels that belong to them)."""
    for w in widgets:
        if w is None:
            continue
        w.setVisible(visible)
        p = w.parentWidget()
        lay = p.layout() if p is not None else None
        if isinstance(lay, QFormLayout):
            lbl = lay.labelForField(w)
            if lbl is not None:
                lbl.setVisible(visible)


def afterInit(cls, attach):
    """Run ``attach(self)`` after ``cls.__init__`` (module-tail layout; cited lines above stay put).

    Unlike datum_picker.wrapInit a failure is NOT swallowed: a layout that did not build is a defect
    the dialog tests must see.
    """
    original = cls.__init__

    def __init__(self, *args, **kwargs):
        original(self, *args, **kwargs)
        attach(self)

    __init__.__wrapped__ = original
    cls.__init__ = __init__


def storedCurvePoints(fanCurveName):
    """The number of rows of the stored fan curve named `fanCurveName` (0 when none / unreadable)."""
    try:
        if fanCurveName is None or fanCurveName.int == 0:
            return 0
        from foamflow_core.natural_name_uuid import uuidToNnstr
        from foamflow.coredb.project import Project
        df = Project.instance().fileDB().getDataFrame(uuidToNnstr(fanCurveName))
        return 0 if df is None else len(df.index)
    except Exception:  # noqa: BLE001 - a status line only; the curve itself is read on Show/Edit
        return 0


def fanCurveRow(dialog, label, button, layout, objectName='fanCurveStatus'):
    """Make the fan-curve row 'Fan curve (P-Q)  <status>  [Show/Edit]' (rule 6, the fan family).

    `label` and `button` are the existing .ui widgets (kept); a status label is inserted between them
    in `layout` (their QHBoxLayout).  The status follows the stored curve and every accepted edit.
    The Show/Edit button is secondary (never the default button); OK is.
    """
    label.setText(dialog.tr('Fan curve (P-Q)'))
    status = QLabel(dialog)
    status.setObjectName(objectName)
    idx = layout.indexOf(button)
    layout.insertWidget(max(0, idx), status)
    layout.insertStretch(layout.indexOf(button))
    button.setAutoDefault(False)
    button.setDefault(False)

    # The closures stored on the dialog hold it only weakly: a strong reference makes a dialog -> closure ->
    # dialog cycle, the wrapper then outlives the C++ dialog until a later gc pass frees it a second time
    # (heap corruption 0xc0000374 in the fan recordings, GW.6 2026-12-08).
    import weakref
    import shiboken6
    ref = weakref.ref(dialog)

    def refresh():
        d = ref()
        if d is None or not shiboken6.isValid(status):
            return
        tracked = getattr(d, '_fanCurve', None)
        if tracked is not None and not tracked.isNone():
            n = len(tracked.data() or [])
        else:
            n = storedCurvePoints(getattr(d, '_fanCurveName', None))
        status.setText(curveStatusText([None] * n))
    refresh()
    accepted = getattr(type(dialog), '_fanCurveAccepted')

    def _accepted(*a):
        d = ref()
        if d is not None:
            accepted(d, *a)
            refresh()
    dialog._fanCurveAccepted = _accepted
    dialog._fanCurveStatusRefresh = refresh
    return status


def okIsDefault(ok, *others):
    """OK is the primary (default) button; the other buttons are not."""
    for b in others:
        if b is not None:
            b.setAutoDefault(False)
            b.setDefault(False)
    ok.setAutoDefault(True)
    ok.setDefault(True)


def sizeToContent(dialog):
    """Fit the dialog to its rows, never below the house minimum its .ui sets (500 x 400 for the BC
    dialogs, pinned by test_phase5_crosscutting_audit.test_dialog_ux_compliance)."""
    dialog.adjustSize()


def boxWidget(layout, widget, title, objectName):
    """Put `widget` (already in `layout`) inside a new QGroupBox `title` at the same position."""
    from PySide6.QtWidgets import QGroupBox
    idx = layout.indexOf(widget)
    group = QGroupBox(title, widget.parentWidget())
    group.setObjectName(objectName)
    inner = QVBoxLayout(group)
    layout.removeWidget(widget)
    inner.addWidget(widget)
    layout.insertWidget(max(0, idx), group)
    return group
