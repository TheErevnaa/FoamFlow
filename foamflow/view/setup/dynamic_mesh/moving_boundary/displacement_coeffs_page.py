# -*- coding: utf-8 -*-
"""Parameter page for the pointDisplacement patch fields that carry their own coefficients
(BFS-013, MA-045). The keys are those read by the v13 constructors, see
foamflow/base/dynamic_mesh/point_displacement.py.
"""
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFormLayout, QGroupBox, QLineEdit, QPlainTextEdit,
                               QSpinBox, QVBoxLayout, QWidget)

from foamflow.base.base import BatchableNumber, Function1Scalar
from foamflow.base.constants import Function1Type
from foamflow.base.dynamic_mesh.moving_boundary import PointMotionType
from foamflow.base.dynamic_mesh.point_displacement import PointDisplacementCoeffs, ProjectMode
from foamflow.commands.dynamic_mesh import boundary_rules
from foamflow.view.setup.models.DPM.function1_widget import Function1ScalarWidget
from foamflow.view.widgets.vector_widget import VectorWidget
from widgets.pfloat_line_edit import PFloatLineEdit


class _OptionalRamp(QWidget):
    """A Function1<scalar> that is only written when ticked (v13 default: constant 1)."""

    def __init__(self, label, name, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.enabled = QCheckBox(label, self)
        self.enabled.setObjectName(f'{name}Enabled')
        self.function = Function1ScalarWidget(self)
        self.function.setObjectName(name)
        self.function.setup([Function1Type.CONSTANT, Function1Type.TABLE])
        self.function.setData(Function1Scalar(constant=BatchableNumber('1')))
        self.function.setEnabled(False)
        self.enabled.toggled.connect(self.function.setEnabled)
        layout.addWidget(self.enabled)
        layout.addWidget(self.function)

    def load(self, value):
        self.enabled.setChecked(value is not None)
        self.function.setData(value if value is not None else Function1Scalar(constant=BatchableNumber('1')))

    def values(self):
        """None when unticked, else {type, constant, table} as the widget holds them."""
        if not self.enabled.isChecked():
            return None
        f = self.function
        table = f._inputs[Function1Type.TABLE].data() or []
        return {'type': f._type.currentData().value, 'constant': f._constant.text(),
                'table': [[row.t, row.v] for row in table]}

    def value(self, current):
        """boundary_rules.ramp_value (the check validate('Ramp') and the update)."""
        return boundary_rules.ramp_value(current, self.values())


class DisplacementCoeffsPage(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        outer = QVBoxLayout(self)

        self._common = QGroupBox(self.tr('Oscillation'), self)
        form = QFormLayout(self._common)
        self.amplitude = VectorWidget(self)
        self.amplitude.setObjectName('amplitude')
        self.omega = PFloatLineEdit(self)
        self.omega.setObjectName('omega')
        self.angularAmplitude = PFloatLineEdit(self)
        self.angularAmplitude.setObjectName('angularAmplitude')
        self.axis = VectorWidget(self)
        self.axis.setObjectName('axis')
        self.origin = VectorWidget(self)
        self.origin.setObjectName('origin')
        self.angle0 = PFloatLineEdit(self)
        self.angle0.setObjectName('angle0')
        self._rows = {}
        for key, label, widget in (
                ('amplitude', self.tr('Amplitude (m)'), self.amplitude),
                ('angularAmplitude', self.tr('Amplitude (rad)'), self.angularAmplitude),
                ('omega', self.tr('Angular frequency omega (rad/s)'), self.omega),
                ('axis', self.tr('Axis'), self.axis),
                ('origin', self.tr('Origin (m)'), self.origin),
                ('angle0', self.tr('Initial angle (rad)'), self.angle0)):
            form.addRow(label, widget)
            self._rows[key] = widget
        self._form = form

        self._wave = QGroupBox(self.tr('Wave'), self)
        waveForm = QFormLayout(self._wave)
        self.waveNumber = VectorWidget(self)
        self.waveNumber.setObjectName('waveNumber')
        waveForm.addRow(self.tr('Wave number (1/m)'), self.waveNumber)
        self.startRamp = _OptionalRamp(self.tr('Ramp along the start of the wave (startRamp)'), 'startRamp', self)
        self.endRamp = _OptionalRamp(self.tr('Ramp along the end of the wave (endRamp)'), 'endRamp', self)
        self.timeRamp = _OptionalRamp(self.tr('Ramp in time (timeRamp)'), 'timeRamp', self)
        for ramp in (self.startRamp, self.endRamp, self.timeRamp):
            waveForm.addRow(ramp)

        self._slip = QGroupBox(self.tr('Surface projection'), self)
        slipForm = QFormLayout(self._slip)
        self.projectMode = QComboBox(self)
        self.projectMode.setObjectName('projectMode')
        for pm in ProjectMode:
            self.projectMode.addItem(pm.value, pm)
        self.projectDirection = VectorWidget(self)
        self.projectDirection.setObjectName('projectDirection')
        self.geometry = QPlainTextEdit(self)
        self.geometry.setObjectName('geometry')
        self.geometry.setMaximumHeight(90)
        self.geometry.setPlaceholderText('{"surface.stl": {"type": "triSurfaceMesh", "name": "surface"}}')
        self.wedgePlane = QSpinBox(self)
        self.wedgePlane.setObjectName('wedgePlane')
        self.wedgePlane.setRange(-1, 2)
        self.wedgePlane.setSpecialValueText(self.tr('none'))
        self.frozenPointsZone = QLineEdit(self)
        self.frozenPointsZone.setObjectName('frozenPointsZone')
        slipForm.addRow(self.tr('Project mode'), self.projectMode)
        slipForm.addRow(self.tr('Project direction'), self.projectDirection)
        slipForm.addRow(self.tr('Geometry (JSON sub-dictionary)'), self.geometry)
        slipForm.addRow(self.tr('Wedge plane axis'), self.wedgePlane)
        slipForm.addRow(self.tr('Frozen points zone'), self.frozenPointsZone)

        for group in (self._common, self._wave, self._slip):
            outer.addWidget(group)
        outer.addStretch()
        self._type = PointMotionType.OSCILLATING_DISPLACEMENT

    def load(self, coeffs: PointDisplacementCoeffs, ptype: PointMotionType):
        self._type = ptype
        self.amplitude.setVector(coeffs.amplitude)
        self.omega.setPFloat(coeffs.omega)
        self.angularAmplitude.setPFloat(coeffs.angularAmplitude)
        self.axis.setVector(coeffs.axis)
        self.origin.setVector(coeffs.origin)
        self.angle0.setPFloat(coeffs.angle0)
        self.waveNumber.setVector(coeffs.waveNumber)
        self.startRamp.load(coeffs.startRamp)
        self.endRamp.load(coeffs.endRamp)
        self.timeRamp.load(coeffs.timeRamp)
        self.projectMode.setCurrentIndex(self.projectMode.findData(coeffs.projectMode))
        self.projectDirection.setVector(coeffs.projectDirection)
        self.geometry.setPlainText(coeffs.geometry if coeffs.geometry.strip() not in ('', '{}') else '')
        self.wedgePlane.setValue(coeffs.wedgePlane)
        self.frozenPointsZone.setText(coeffs.frozenPointsZone)

        angular = ptype == PointMotionType.ANGULAR_OSCILLATING_DISPLACEMENT
        wave = ptype == PointMotionType.WAVE_DISPLACEMENT
        slip = ptype == PointMotionType.SURFACE_SLIP_DISPLACEMENT
        for key, visible in (('amplitude', not angular), ('angularAmplitude', angular), ('axis', angular),
                             ('origin', angular), ('angle0', angular)):
            self._form.setRowVisible(self._rows[key], visible)
        self._common.setVisible(not slip)
        self._wave.setVisible(wave)
        self._slip.setVisible(slip)

    def values(self) -> dict:
        """The page's fields as a plain dict (boundary_rules.DISPLACEMENT_KEYS), texts as typed."""
        def vec(w):
            return [w._x.text(), w._y.text(), w._z.text()]
        return {
            'amplitude': vec(self.amplitude), 'omega': self.omega.text(),
            'angular_amplitude': self.angularAmplitude.text(), 'axis': vec(self.axis), 'origin': vec(self.origin),
            'angle0': self.angle0.text(), 'wave_number': vec(self.waveNumber),
            'start_ramp': self.startRamp.values(), 'end_ramp': self.endRamp.values(),
            'time_ramp': self.timeRamp.values(),
            'project_mode': self.projectMode.currentData().value, 'project_direction': vec(self.projectDirection),
            'geometry': self.geometry.toPlainText(), 'wedge_plane': self.wedgePlane.value(),
            'frozen_points_zone': self.frozenPointsZone.text(),
        }

    def apply(self, coeffs: PointDisplacementCoeffs):
        """Raises ValueError (with a message for the user) on invalid input
        (boundary_rules.apply_displacement, the rule dynamic_mesh.moving_boundary.update uses)."""
        boundary_rules.apply_displacement(coeffs, self._type, self.values())
