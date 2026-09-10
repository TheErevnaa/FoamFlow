# -*- coding: utf-8 -*-
"""Guided moving-boundary motion-solver / diffusivity controls.

Extracted from DynamicMeshPage into a dedicated, self-contained widget so the
v13 motion-solver flavor, diffusivity, velocity component, and directional
diffusivity coefficients are first-class guided controls (not buried in the
programmatic advanced-options group). load()/apply() round-trip the
DynamicMeshAdvancedOptions model; apply() raises ValueError on invalid input so
the host page can surface the warning.
"""

from PySide6.QtWidgets import (
    QComboBox, QFormLayout, QGroupBox, QHBoxLayout, QLabel, QWidget,
)

from foamflow.openfoam.v13.dynamic_mesh_options import get_dynamic_mesh_options_registry
from foamflow_core.pfloat import PFloat
from widgets.pfloat_line_edit import PFloatLineEdit


class MovingBoundarySolverGroup(QGroupBox):
    def __init__(self, parent=None):
        super().__init__('OpenFOAM 13 Motion Solver', parent)

        registry = get_dynamic_mesh_options_registry()
        form = QFormLayout(self)

        self.motionSolver = QComboBox(self)
        self.motionSolver.setObjectName('motionSolver')
        for solver, spec in registry.motion_solvers.items():
            self.motionSolver.addItem(spec.display_name, solver)

        self.diffusivity = QComboBox(self)
        self.diffusivity.setObjectName('diffusivity')
        for diffusivity, spec in registry.diffusivity.items():
            self.diffusivity.addItem(spec.display_name, diffusivity)

        self.component = QComboBox(self)
        self.component.setObjectName('component')
        for component in ('x', 'y', 'z'):
            self.component.addItem(component, component)

        self._directionalWidget = QWidget(self)
        directionalLayout = QHBoxLayout(self._directionalWidget)
        directionalLayout.setContentsMargins(0, 0, 0, 0)
        self.directionalX = PFloatLineEdit('1', self._directionalWidget)
        self.directionalX.setObjectName('directionalX')
        self.directionalY = PFloatLineEdit('1', self._directionalWidget)
        self.directionalY.setObjectName('directionalY')
        self.directionalZ = PFloatLineEdit('1', self._directionalWidget)
        self.directionalZ.setObjectName('directionalZ')
        self.directionalX.setToolTip(self.tr('OpenFOAM directional diffusivity X coefficient'))
        self.directionalY.setToolTip(self.tr('OpenFOAM directional diffusivity Y coefficient'))
        self.directionalZ.setToolTip(self.tr('OpenFOAM directional diffusivity Z coefficient'))
        for label, editor in (
            (self.tr('X coefficient'), self.directionalX),
            (self.tr('Y coefficient'), self.directionalY),
            (self.tr('Z coefficient'), self.directionalZ),
        ):
            directionalLayout.addWidget(QLabel(label, self._directionalWidget))
            directionalLayout.addWidget(editor)

        # Six-DoF rigid-body mover fields (v13 sixDoFRigidBodyMotion). The body
        # itself is authored on the moving boundary; these are the mover-only
        # mesh-morphing distances and initial state, so they belong beside the
        # solver that reads them rather than in a separate panel.
        self.sixDoFInner = PFloatLineEdit('0', self)
        self.sixDoFInner.setObjectName('sixDoFInnerDistance')
        self.sixDoFInner.setToolTip(self.tr(
            'Distance from the moving patches within which the mesh moves rigidly'))
        self.sixDoFOuter = PFloatLineEdit('0', self)
        self.sixDoFOuter.setObjectName('sixDoFOuterDistance')
        self.sixDoFOuter.setToolTip(self.tr(
            'Distance beyond which the mesh is undeformed'))

        self._sixDoFVelocityWidget = QWidget(self)
        velocityLayout = QHBoxLayout(self._sixDoFVelocityWidget)
        velocityLayout.setContentsMargins(0, 0, 0, 0)
        self.sixDoFVelocityX = PFloatLineEdit('0', self._sixDoFVelocityWidget)
        self.sixDoFVelocityX.setObjectName('sixDoFVelocityX')
        self.sixDoFVelocityY = PFloatLineEdit('0', self._sixDoFVelocityWidget)
        self.sixDoFVelocityY.setObjectName('sixDoFVelocityY')
        self.sixDoFVelocityZ = PFloatLineEdit('0', self._sixDoFVelocityWidget)
        self.sixDoFVelocityZ.setObjectName('sixDoFVelocityZ')
        for _name, _editor in (('sixDoFVelocityX', self.sixDoFVelocityX),
                               ('sixDoFVelocityY', self.sixDoFVelocityY),
                               ('sixDoFVelocityZ', self.sixDoFVelocityZ)):
            _editor.setObjectName(_name)
        for label, editor in (
            (self.tr('X'), self.sixDoFVelocityX),
            (self.tr('Y'), self.sixDoFVelocityY),
            (self.tr('Z'), self.sixDoFVelocityZ),
        ):
            velocityLayout.addWidget(QLabel(label, self._sixDoFVelocityWidget))
            velocityLayout.addWidget(editor)

        self._sixDoFStateWidget = QWidget(self)
        stateLayout = QHBoxLayout(self._sixDoFStateWidget)
        stateLayout.setContentsMargins(0, 0, 0, 0)
        self.sixDoFAngularMomentumX = PFloatLineEdit('0', self._sixDoFStateWidget)
        self.sixDoFAngularMomentumX.setObjectName('sixDoFAngularMomentumX')
        self.sixDoFAngularMomentumY = PFloatLineEdit('0', self._sixDoFStateWidget)
        self.sixDoFAngularMomentumY.setObjectName('sixDoFAngularMomentumY')
        self.sixDoFAngularMomentumZ = PFloatLineEdit('0', self._sixDoFStateWidget)
        self.sixDoFAngularMomentumZ.setObjectName('sixDoFAngularMomentumZ')
        for _name, _editor in (('sixDoFAngularMomentumX', self.sixDoFAngularMomentumX),
                               ('sixDoFAngularMomentumY', self.sixDoFAngularMomentumY),
                               ('sixDoFAngularMomentumZ', self.sixDoFAngularMomentumZ)):
            _editor.setObjectName(_name)
        for label, editor in (
            (self.tr('X'), self.sixDoFAngularMomentumX),
            (self.tr('Y'), self.sixDoFAngularMomentumY),
            (self.tr('Z'), self.sixDoFAngularMomentumZ),
        ):
            stateLayout.addWidget(QLabel(label, self._sixDoFStateWidget))
            stateLayout.addWidget(editor)

        form.addRow(self.tr('Motion Solver'), self.motionSolver)
        form.addRow(self.tr('Diffusivity'), self.diffusivity)
        form.addRow(self.tr('Velocity Component'), self.component)
        form.addRow(self.tr('Directional Diffusivity Coefficients'), self._directionalWidget)
        form.addRow(self.tr('Six-DoF Inner Distance'), self.sixDoFInner)
        form.addRow(self.tr('Six-DoF Outer Distance'), self.sixDoFOuter)
        form.addRow(self.tr('Six-DoF Initial Velocity'), self._sixDoFVelocityWidget)
        form.addRow(self.tr('Six-DoF Initial Angular Momentum'), self._sixDoFStateWidget)

        self.motionSolver.currentIndexChanged.connect(self.refreshEnabled)
        self.diffusivity.currentIndexChanged.connect(self.refreshEnabled)
        self.refreshEnabled()

    def load(self, options):
        self.motionSolver.setCurrentIndex(
            max(0, self.motionSolver.findData(options.movingBoundaryMotionSolver)))
        self.diffusivity.setCurrentIndex(
            max(0, self.diffusivity.findData(options.movingBoundaryDiffusivity)))
        self.component.setCurrentIndex(
            max(0, self.component.findData(options.movingBoundaryComponent or 'x')))
        directional = (list(options.movingBoundaryDirectionalDiffusivity or []) + ['1', '1', '1'])[:3]
        self.directionalX.setPFloat(PFloat(str(directional[0])))
        self.directionalY.setPFloat(PFloat(str(directional[1])))
        self.directionalZ.setPFloat(PFloat(str(directional[2])))
        self.sixDoFInner.setPFloat(PFloat(str(options.sixDoFInnerDistance or '0')))
        self.sixDoFOuter.setPFloat(PFloat(str(options.sixDoFOuterDistance or '0')))
        velocity = (list(options.sixDoFVelocity or []) + ['0', '0', '0'])[:3]
        self.sixDoFVelocityX.setPFloat(PFloat(str(velocity[0])))
        self.sixDoFVelocityY.setPFloat(PFloat(str(velocity[1])))
        self.sixDoFVelocityZ.setPFloat(PFloat(str(velocity[2])))
        angular = (list(options.sixDoFAngularMomentum or []) + ['0', '0', '0'])[:3]
        self.sixDoFAngularMomentumX.setPFloat(PFloat(str(angular[0])))
        self.sixDoFAngularMomentumY.setPFloat(PFloat(str(angular[1])))
        self.sixDoFAngularMomentumZ.setPFloat(PFloat(str(angular[2])))
        self.refreshEnabled()

    def apply(self, options):
        """Write the controls into a DynamicMeshAdvancedOptions. Raises
        ValueError (from PFloatLineEdit.pFloat) on invalid coefficients."""
        options.movingBoundaryMotionSolver = self.motionSolver.currentData()
        options.movingBoundaryDiffusivity = self.diffusivity.currentData()
        options.movingBoundaryComponent = self.component.currentData() or 'x'
        dx = self.directionalX.pFloat(self.tr('Directional Diffusivity X coefficient'))
        dy = self.directionalY.pFloat(self.tr('Directional Diffusivity Y coefficient'))
        dz = self.directionalZ.pFloat(self.tr('Directional Diffusivity Z coefficient'))
        options.movingBoundaryDirectionalDiffusivity = [str(dx), str(dy), str(dz)]
        if self.motionSolver.currentData() == 'sixDoFRigidBodyMotion':
            options.sixDoFInnerDistance = str(
                self.sixDoFInner.pFloat(self.tr('Six-DoF Inner Distance')))
            options.sixDoFOuterDistance = str(
                self.sixDoFOuter.pFloat(self.tr('Six-DoF Outer Distance')))
            options.sixDoFVelocity = [
                str(self.sixDoFVelocityX.pFloat(self.tr('Initial Velocity X'))),
                str(self.sixDoFVelocityY.pFloat(self.tr('Initial Velocity Y'))),
                str(self.sixDoFVelocityZ.pFloat(self.tr('Initial Velocity Z'))),
            ]
            options.sixDoFAngularMomentum = [
                str(self.sixDoFAngularMomentumX.pFloat(self.tr('Angular Momentum X'))),
                str(self.sixDoFAngularMomentumY.pFloat(self.tr('Angular Momentum Y'))),
                str(self.sixDoFAngularMomentumZ.pFloat(self.tr('Angular Momentum Z'))),
            ]

    def refreshEnabled(self):
        solver = self.motionSolver.currentData()
        diffusivity = self.diffusivity.currentData()
        usesDirectionalComponent = solver == 'velocityComponentLaplacian'
        self.component.setEnabled(usesDirectionalComponent)
        self._directionalWidget.setEnabled(
            usesDirectionalComponent or diffusivity == 'directional')
        isSixDoF = solver == 'sixDoFRigidBodyMotion'
        for widget in (self.sixDoFInner, self.sixDoFOuter,
                       self._sixDoFVelocityWidget, self._sixDoFStateWidget):
            widget.setEnabled(isSixDoF)
