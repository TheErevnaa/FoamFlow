# -*- coding: utf-8 -*-
"""Optional rigidBodyMotion mover settings (SMC-046).

rigidBodyMeshMotion.C:183-190  ramp        Function1<scalar>, default OneConstant (no ramp)
rigidBodyMeshMotion.C:118      pointZones  wordReList, default empty
rigidBodyMeshMotionSolver.C:113-124  rigidBodyMotionSolver: the mesh follows a displacement motion
                                     solver (`meshSolver` sub-dictionary) instead of the interpolation
"""

from PySide6.QtWidgets import QCheckBox, QComboBox, QFormLayout, QLineEdit, QWidget

from foamflow.base.base import BatchableNumber, Function1Scalar
from foamflow.base.constants import Function1Type
from foamflow.base.dynamic_mesh.rigid_body_dynamics import RigidBodyDynamics
from foamflow.commands.dynamic_mesh import rbd_rules
from foamflow.view.setup.models.DPM.function1_widget import Function1ScalarWidget

from .widget_values import function1_values


class RigidBodyExtraOptions(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        form = QFormLayout(self)
        form.setContentsMargins(0, 0, 0, 0)

        self.rampEnabled = QCheckBox(self.tr('Ramp the applied forces'), self)
        self.rampEnabled.setObjectName('rbdRampEnabled')
        self.ramp = Function1ScalarWidget(self)
        self.ramp.setObjectName('rbdRamp')
        self.ramp.setup([Function1Type.CONSTANT, Function1Type.TABLE])
        self.ramp.setData(Function1Scalar(constant=BatchableNumber('1')))
        self.ramp.setEnabled(False)
        self.rampEnabled.toggled.connect(self.ramp.setEnabled)

        self.pointZones = QLineEdit(self)
        self.pointZones.setObjectName('rbdPointZones')
        self.pointZones.setPlaceholderText(self.tr('space separated point zone names (optional)'))

        form.addRow(self.rampEnabled)
        form.addRow(self.tr('Ramp function (of time)'), self.ramp)
        form.addRow(self.tr('Point zones'), self.pointZones)

        # GAP-V04-17: rigidBodyMotion (interpolation) or rigidBodyMotionSolver (a displacement solver)
        self.meshMotion = QComboBox(self)
        self.meshMotion.setObjectName('rbdMeshMotion')
        self.meshMotion.addItem(self.tr('Interpolated from the bodies (rigidBodyMotion)'), '')
        self.meshMotion.addItem(self.tr('Solved: displacementLaplacian (rigidBodyMotionSolver)'), 'displacementLaplacian')
        self.meshMotion.addItem(self.tr('Solved: displacementSBRStress (rigidBodyMotionSolver)'), 'displacementSBRStress')
        self.meshDiffusivity = QComboBox(self)
        self.meshDiffusivity.setObjectName('rbdMeshDiffusivity')
        for d in ('inverseDistance', 'inverseFaceDistance', 'inversePointDistance', 'inverseVolume', 'uniform'):
            self.meshDiffusivity.addItem(d, d)
        self.meshDiffusivity.setToolTip(self.tr('Diffusivity of the mesh solver; the distance kinds measure '
                                                'from the patches of the bodies'))
        form.addRow(self.tr('Mesh motion'), self.meshMotion)
        form.addRow(self.tr('Mesh solver diffusivity'), self.meshDiffusivity)
        self._form = form
        self.meshMotion.currentIndexChanged.connect(self._meshMotionChanged)
        self._meshMotionChanged()

    def _meshMotionChanged(self):
        self._form.setRowVisible(self.meshDiffusivity, bool(self.meshMotion.currentData()))

    def load(self, rbd: RigidBodyDynamics):
        self.rampEnabled.setChecked(rbd.ramp is not None)
        self.ramp.setData(rbd.ramp if rbd.ramp is not None else Function1Scalar(constant=BatchableNumber('1')))
        self.pointZones.setText(' '.join(rbd.pointZones))
        self.meshMotion.setCurrentIndex(max(0, self.meshMotion.findData(getattr(rbd, 'meshSolver', ''))))
        self.meshDiffusivity.setCurrentIndex(
            max(0, self.meshDiffusivity.findData(getattr(rbd, 'meshSolverDiffusivity', 'inverseDistance'))))

    def values(self) -> dict:
        """The options as plain values (dynamic_mesh.rigid_body.extra_options.set)."""
        return {'ramp_enabled': self.rampEnabled.isChecked(), 'ramp': function1_values(self.ramp),
                'point_zones': self.pointZones.text(), 'mesh_motion': self.meshMotion.currentData() or '',
                'mesh_diffusivity': self.meshDiffusivity.currentData() or 'inverseDistance'}

    def apply(self, rbd: RigidBodyDynamics):
        """The rule the rigid-body commands use (rbd_rules.apply_extra_options); ValueError names
        the field and leaves ``rbd`` as it was."""
        rbd_rules.apply_extra_options(rbd, self.values())
