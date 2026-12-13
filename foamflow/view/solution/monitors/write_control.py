# -*- coding: utf-8 -*-
"""The Write Control row of the monitor dialogs (R2-fix3 T GG-688, GG-753..758, GG-785, GG-797, GG-806).

A monitor is written every Write Interval time steps, or at the case's write
times (the `writeControl writeTime` of the v13 tutorials). The combo sits
beside the Write Interval field, which it disables for write time.
"""
from PySide6.QtWidgets import QCheckBox, QComboBox, QFormLayout, QLabel

from foamflow.commands.monitors.options import FIXED_LOCATION_SCHEMES, WRITE_CONTROLS, interval_enabled
from foamflow.commands.monitors.options import parse_write_interval


def addWriteControlRow(ui) -> QComboBox:
    """Insert a Write Control row under Write Interval in the form that holds it."""
    interval = ui.writeInterval
    combo = QComboBox(interval.parentWidget())
    combo.setObjectName('writeControl')
    for value, text in WRITE_CONTROLS:  # v13 timeControl.C:32-43 (commands/monitors/options.py)
        combo.addItem(combo.tr(text), value)
    layout = interval.parentWidget().layout()
    if isinstance(layout, QFormLayout):
        row, _ = layout.getWidgetPosition(interval)
        layout.insertRow(row + 1, QLabel(combo.tr('Write Control'), interval.parentWidget()), combo)
    else:  # no form to join: put the combo in the dialog's own layout
        layout.addWidget(combo)
    combo.currentIndexChanged.connect(lambda _=0: interval.setEnabled(interval_enabled(combo.currentData())))
    combo.currentIndexChanged.connect(lambda _=0: interval.setToolTip(intervalToolTip(combo.currentData())))
    interval.setToolTip(intervalToolTip(combo.currentData()))
    return combo


# Q3 (owner decision 2026-12-02): under timeStep v13 runs the function object every step for any interval of
# 1 or less (timeControl.C:262-266); the box says so.
TIME_STEP_INTERVAL_TIP = 'Whole time steps; 1 or less = every step.'


def intervalToolTip(writeControl) -> str:
    return TIME_STEP_INTERVAL_TIP if (writeControl or 'timeStep') == 'timeStep' else ''


def loadWriteControl(combo: QComboBox, base) -> None:
    combo.setCurrentIndex(max(0, combo.findData(getattr(base, 'writeControl', 'timeStep'))))
    combo.currentIndexChanged.emit(combo.currentIndex())


def readWriteControl(combo: QComboBox) -> str:
    return combo.currentData() or 'timeStep'


def addFullVectorItem(componentCombo) -> None:
    """GG-077/GG-640: offer all three components of a vector field (monitor.FULL_VECTOR)."""
    from foamflow.base.monitor.monitor import FULL_VECTOR
    componentCombo.addItem(componentCombo.tr('Vector (all components)'), FULL_VECTOR)


def parseWriteInterval(text: str, name: str, writeControl: str = 'timeStep') -> str:
    """The Write Interval text for `writeControl` (the rule: commands/monitors/options.py)."""
    return parse_write_interval(text, name, writeControl)


def addProbeRows(ui):
    """R2-fix5 GFOS MA-034: Fixed Locations and Interpolation Scheme rows of the point monitor (probes.C:282-303).

    Returns (fixedLocations checkbox, interpolationScheme combo). The scheme only applies to fixed locations."""
    anchor = ui.writeInterval
    parent = anchor.parentWidget()
    fixed = QCheckBox(parent.tr('Fixed Locations'), parent)
    fixed.setObjectName('fixedLocations')
    fixed.setChecked(True)
    fixed.setToolTip(parent.tr('Off: the probes follow a moving mesh (the scheme is then always cell).'))
    scheme = QComboBox(parent)
    scheme.setObjectName('interpolationScheme')
    for name in FIXED_LOCATION_SCHEMES:
        scheme.addItem(name, name)
    layout = parent.layout()
    if isinstance(layout, QFormLayout):
        row, _ = layout.getWidgetPosition(anchor)
        layout.insertRow(row + 2, QLabel(parent.tr('Probe Locations'), parent), fixed)
        layout.insertRow(row + 3, QLabel(parent.tr('Interpolation Scheme'), parent), scheme)
    else:
        layout.addWidget(fixed)
        layout.addWidget(scheme)
    fixed.toggled.connect(scheme.setEnabled)
    return fixed, scheme
