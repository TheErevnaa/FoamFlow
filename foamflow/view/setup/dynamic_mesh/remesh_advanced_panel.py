# -*- coding: utf-8 -*-
"""The Advanced group of the Moving-Body Remeshing panel (FA-A76-3, -8 .. -13, FA-A77-8, -9; user decision D10).

One collapsed group ("Advanced settings") with a sub-group per heading of ``remesh_advanced.SECTIONS``. Every row of
``remesh_advanced.ROWS`` is one control whose default is the constant the pipeline used before, so a project that
never opens the group runs as it did. The panel (``remesh_panel.py``) calls ``build`` once, ``load`` with
its settings, ``values`` for the plain dict it applies and ``set_enabled`` from its enable logic; the controls are in ``panel._advanced`` ({tag: widget}).
"""
from enum import Enum

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QComboBox, QLineEdit, QToolButton, QVBoxLayout, QWidget

from foamflow.base.dynamic_mesh import remesh_advanced as ra
from foamflow.view.widgets.narrow_widgets import WrapCheckBox

_ENUM_LABELS = {ra.FeatureSnap: ra.FEATURE_SNAP_LABELS, ra.CornerKinds: ra.CORNER_KINDS_LABELS}


def object_name(row) -> str:
    suffix = {'bool': 'Check', 'int': 'Spin', 'float': 'Spin', 'str': 'Edit'}.get(row.kind, 'Combo')
    return 'remeshAdv' + row.tag[0].upper() + row.tag[1:] + suffix


def _default_text(row) -> str:
    if row.kind == 'bool':
        return 'on' if row.default else 'off'
    if isinstance(row.default, Enum):
        return _ENUM_LABELS[row.kind][row.default]
    if row.kind == 'str':
        return row.default or '(empty)'
    return f'{row.default:g}'


def _control(row, parent):
    from foamflow.view.setup.dynamic_mesh import remesh_panel as rp
    tip = f"{row.tip}\nDefault {_default_text(row)} (the value the remesh pipeline always used)."
    if row.kind == 'bool':
        w = WrapCheckBox(row.label, parent)
        w.setObjectName(object_name(row))
        w.setChecked(bool(row.default))
        w.setToolTip(tip)
        return w
    if row.kind == 'str':
        w = QLineEdit(parent)
        w.setObjectName(object_name(row))
        w.setText(row.default)
        w.setPlaceholderText('field low high; ...')
        w.setToolTip(tip)
        return w
    if row.kind in ('int', 'float'):
        step = None if row.decimals is None else (0.1 if row.default and abs(row.default) < 10 else 1.0)
        return rp._spin(parent, object_name(row), row.lo, row.hi, row.default, tip, row.decimals, step)
    w = rp._combo(parent, object_name(row))
    for member in row.kind:
        w.addItem(_ENUM_LABELS[row.kind][member], member)
    w.setCurrentIndex(w.findData(row.default))
    w.setToolTip(tip)
    return w


def build(panel, parent):
    """The collapsed group (object name ``remeshAdvancedGroup``); one sub-group per section."""
    from foamflow.view.setup.dynamic_mesh import remesh_panel as rp
    outer = QWidget(parent)
    outer.setObjectName('remeshAdvancedGroup')
    box = QVBoxLayout(outer)
    box.setContentsMargins(0, 0, 0, 0)
    box.setSpacing(2)

    toggle = QToolButton(outer)
    toggle.setObjectName('remeshAdvancedToggle')
    toggle.setText("Advanced settings")
    toggle.setCheckable(True)
    toggle.setChecked(False)
    toggle.setArrowType(Qt.ArrowType.RightArrow)
    toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
    toggle.setStyleSheet('QToolButton { font-weight: bold; }')
    box.addWidget(toggle)

    body = QWidget(outer)
    body.setObjectName('remeshAdvancedBody')
    inner = QVBoxLayout(body)
    inner.setContentsMargins(0, 0, 0, 0)
    inner.setSpacing(8)
    body.setVisible(False)
    box.addWidget(body)
    inner.addWidget(rp._note("Values the remesh pipeline used as fixed constants. Every default is that constant, "
                             "so a run with nothing changed here behaves exactly as before. Change one only for a "
                             "case that needs it.", 'remeshAdvancedGuidance', body))

    def expand(on):
        body.setVisible(on)
        toggle.setArrowType(Qt.ArrowType.DownArrow if on else Qt.ArrowType.RightArrow)
    toggle.toggled.connect(expand)

    panel._advanced = {}
    panel._advancedToggle = toggle
    panel._advancedBody = body
    for key, title in ra.SECTIONS:
        group, form = rp._group(title, 'remeshAdv' + key[0].upper() + key[1:] + 'Group', body)
        for row in (r for r in ra.ROWS if r.section == key):
            w = _control(row, group)
            panel._advanced[row.tag] = w
            if row.kind == 'bool':
                form.addRow(w)
            else:
                form.addRow(row.label + (f' ({row.unit})' if row.unit and row.unit not in row.label else ''), w)
        inner.addWidget(group)
    return outer


def widgets(panel):
    return list(panel._advanced.values())


def _get_widget(w, row):
    if row.kind == 'bool':
        return w.isChecked()
    if row.kind == 'str':
        return w.text().strip()
    if row.kind == 'int':
        return int(w.value())
    if row.kind == 'float':
        return float(w.value())
    return w.currentData()


def _set_widget(w, row, value):
    if row.kind == 'bool':
        w.setChecked(bool(value))
    elif row.kind == 'str':
        w.setText(str(value))
    elif row.kind in ('int', 'float'):
        w.setValue(value)
    else:
        i = w.findData(value)
        w.setCurrentIndex(i if i >= 0 else w.findData(row.default))


def load(panel, s):
    adv = getattr(s, 'advanced', None) or ra.RemeshAdvanced()
    for row in ra.ROWS:
        _set_widget(panel._advanced[row.tag], row, getattr(adv, row.attr))


def values(panel) -> dict:
    """The group's values as plain-dict keys (``advanced.<attr>``) of foamflow.commands.remesh.rules."""
    out = {'advanced.' + row.attr: _get_widget(panel._advanced[row.tag], row) for row in ra.ROWS}
    return out


def set_enabled(panel, local):
    """The pipeline these values drive runs for the local-window formulation only."""
    why = "" if local else "Choose the local window formulation first: the whole-mesh formulation never remeshes."
    for w in widgets(panel):
        w.setEnabled(local)
        base = w.toolTip().split('\n\n[')[0]
        w.setToolTip(base + ("\n\n[Disabled: " + why + "]" if why else ""))
