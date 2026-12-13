# -*- coding: utf-8 -*-
"""Parameter page for the inkJet and interpolator fvMeshMovers (SMC-043).

inkJet_fvMeshMover.C:48-50    amplitude, frequency, refPlaneX
interpolator_fvMeshMover.C:54 displacement; dynamicMeshPointInterpolator.C:41-42 field, interpolationScheme
"""

from PySide6.QtWidgets import QCheckBox, QFormLayout, QGroupBox, QLineEdit, QVBoxLayout, QWidget

from foamflow.base.dynamic_mesh.dynamic_mesh import MoverType


class SimpleMoverPage(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)

        self._inkJetGroup = QGroupBox(self.tr('inkJet mover'), self)
        inkForm = QFormLayout(self._inkJetGroup)
        self.inkJetAmplitude = QLineEdit('0', self)
        self.inkJetAmplitude.setObjectName('inkJetAmplitude')
        self.inkJetFrequency = QLineEdit('0', self)
        self.inkJetFrequency.setObjectName('inkJetFrequency')
        self.inkJetRefPlaneX = QLineEdit('0', self)
        self.inkJetRefPlaneX.setObjectName('inkJetRefPlaneX')
        inkForm.addRow(self.tr('Amplitude'), self.inkJetAmplitude)
        inkForm.addRow(self.tr('Frequency [Hz]'), self.inkJetFrequency)
        inkForm.addRow(self.tr('Reference plane X [m]'), self.inkJetRefPlaneX)

        self._interpolatorGroup = QGroupBox(self.tr('interpolator mover'), self)
        interpForm = QFormLayout(self._interpolatorGroup)
        self.interpolatorField = QLineEdit('pointDisplacement', self)
        self.interpolatorField.setObjectName('interpolatorField')
        self.interpolatorScheme = QLineEdit('linear', self)
        self.interpolatorScheme.setObjectName('interpolatorScheme')
        self.interpolatorDisplacement = QCheckBox(self.tr('Field is a displacement (added to points0)'), self)
        self.interpolatorDisplacement.setObjectName('interpolatorDisplacement')
        self.interpolatorDisplacement.setChecked(True)
        interpForm.addRow(self.tr('Point field (per-time directories)'), self.interpolatorField)
        interpForm.addRow(self.tr('Interpolation scheme'), self.interpolatorScheme)
        interpForm.addRow(self.interpolatorDisplacement)

        layout.addWidget(self._inkJetGroup)
        layout.addWidget(self._interpolatorGroup)
        layout.addStretch()

    def load(self, options, moverType):
        self.inkJetAmplitude.setText(options.inkJetAmplitude)
        self.inkJetFrequency.setText(options.inkJetFrequency)
        self.inkJetRefPlaneX.setText(options.inkJetRefPlaneX)
        self.interpolatorField.setText(options.interpolatorField)
        self.interpolatorScheme.setText(options.interpolatorScheme)
        self.interpolatorDisplacement.setChecked(bool(options.interpolatorDisplacement))
        self._inkJetGroup.setVisible(moverType == MoverType.INK_JET)
        self._interpolatorGroup.setVisible(moverType == MoverType.INTERPOLATOR)

    def values(self) -> dict:
        """The fields as a plain dict (foamflow.commands.dynamic_mesh.rules.SIMPLE_MOVER_KEYS), texts as typed."""
        return {'ink_jet_amplitude': self.inkJetAmplitude.text(), 'ink_jet_frequency': self.inkJetFrequency.text(),
                'ink_jet_ref_plane_x': self.inkJetRefPlaneX.text(), 'interpolator_field': self.interpolatorField.text(),
                'interpolator_scheme': self.interpolatorScheme.text(),
                'interpolator_displacement': self.interpolatorDisplacement.isChecked()}

    def apply(self, options):
        """The rule the command dynamic_mesh.simple_mover.set uses (rules.apply_simple_mover)."""
        from foamflow.commands.dynamic_mesh import rules
        rules.apply_simple_mover(options, self.values())
