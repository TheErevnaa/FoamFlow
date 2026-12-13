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
    QCheckBox, QComboBox, QFormLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit, QWidget,
)

from foamflow.base.dynamic_mesh.dict_utils import dump_dict_text, load_dict_text
from foamflow.base.dynamic_mesh.dynamic_mesh import FLAT_COEFFS_MOTION_SOLVERS, missingMotionSolverKeys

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

        # quadratic / exponential wrap another diffusivity; exponential reads a
        # scalar first; file names a file in constant/ (v13 motionDiffusivity).
        self.diffusivityBase = QComboBox(self)
        self.diffusivityBase.setObjectName('diffusivityBase')
        for base, spec in registry.diffusivity.items():
            if base not in ('quadratic', 'exponential'):
                self.diffusivityBase.addItem(spec.display_name, base)
        self.diffusivityAlpha = PFloatLineEdit('1', self)
        self.diffusivityAlpha.setObjectName('diffusivityAlpha')
        self.diffusivityFile = QLineEdit('motionDiffusivity', self)
        self.diffusivityFile.setObjectName('diffusivityFile')

        # SMC-041: displacementLinear / multiSolidBody / interpolatingSolidBody read their own
        # keys (no `diffusivity`); entered as a YAML/JSON dictionary and written flat.
        self.solverCoeffs = QPlainTextEdit(self)
        self.solverCoeffs.setObjectName('solverCoeffs')
        self.solverCoeffs.setFixedHeight(90)
        self.solverCoeffs.setPlaceholderText(
            'displacementLinear: axis (1 0 0), xFixed, xMoving; displacementLayered: oppositePatches: [top, bottom]\n'
            'interpolatingSolidBody: solidBodyMotionFunction, <fn>Coeffs, patches, CofG, innerDistance, outerDistance\n'
            'multiSolidBody: <cellZone>: {solidBodyMotionFunction: ..., <fn>Coeffs: {...}}')

        self.rigidBodyReport = QCheckBox(self.tr('Report rigid-body state in the log'), self)
        self.rigidBodyReport.setObjectName('rigidBodyReport')

        self.frozenPointsZone = QLineEdit(self)
        self.frozenPointsZone.setObjectName('frozenPointsZone')
        self.frozenPointsZone.setPlaceholderText(self.tr('point zone name (optional)'))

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
        form.addRow(self.tr('Wrapped Diffusivity'), self.diffusivityBase)
        form.addRow(self.tr('Exponential Alpha'), self.diffusivityAlpha)
        form.addRow(self.tr('Diffusivity File (constant/)'), self.diffusivityFile)
        form.addRow(self.tr('Solver Parameters (dictionary)'), self.solverCoeffs)
        form.addRow(self.tr('Component'), self.component)
        form.addRow(self.tr('Frozen Points Zone'), self.frozenPointsZone)
        form.addRow(self.tr('Rigid-body report'), self.rigidBodyReport)
        form.addRow(self.tr('Directional Diffusivity Coefficients'), self._directionalWidget)
        form.addRow(self.tr('Six-DoF Inner Distance'), self.sixDoFInner)
        form.addRow(self.tr('Six-DoF Outer Distance'), self.sixDoFOuter)
        form.addRow(self.tr('Six-DoF Initial Velocity'), self._sixDoFVelocityWidget)
        form.addRow(self.tr('Six-DoF Initial Angular Momentum'), self._sixDoFStateWidget)

        self.motionSolver.currentIndexChanged.connect(self.refreshEnabled)
        self.diffusivity.currentIndexChanged.connect(self.refreshEnabled)
        self.diffusivityBase.currentIndexChanged.connect(self.refreshEnabled)
        self.refreshEnabled()

    def load(self, options):
        self.motionSolver.setCurrentIndex(
            max(0, self.motionSolver.findData(options.movingBoundaryMotionSolver)))
        self.diffusivity.setCurrentIndex(
            max(0, self.diffusivity.findData(options.movingBoundaryDiffusivity)))
        self.diffusivityBase.setCurrentIndex(
            max(0, self.diffusivityBase.findData(options.movingBoundaryDiffusivityBase)))
        self.diffusivityAlpha.setPFloat(PFloat(str(options.movingBoundaryDiffusivityAlpha or '1')))
        self.diffusivityFile.setText(options.movingBoundaryDiffusivityFile or 'motionDiffusivity')
        self.rigidBodyReport.setChecked(bool(options.rigidBodyReport))
        coeffs = getattr(options, 'movingBoundarySolverCoeffs', None) or {}
        self.solverCoeffs.setPlainText(dump_dict_text(coeffs))
        self.frozenPointsZone.setText(options.movingBoundaryFrozenPointsZone or '')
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

    def values(self) -> dict:
        """The controls as a plain dict (the keys of
        foamflow.commands.dynamic_mesh.rules.MOTION_SOLVER_KEYS); texts as typed."""
        return {
            'motion_solver': self.motionSolver.currentData(), 'diffusivity': self.diffusivity.currentData(),
            'diffusivity_base': self.diffusivityBase.currentData() or 'inverseDistance',
            'diffusivity_alpha': self.diffusivityAlpha.text(), 'diffusivity_file': self.diffusivityFile.text(),
            'solver_coeffs': self.solverCoeffs.toPlainText(), 'component': self.component.currentData() or 'x',
            'frozen_points_zone': self.frozenPointsZone.text(), 'rigid_body_report': self.rigidBodyReport.isChecked(),
            'directional_x': self.directionalX.text(), 'directional_y': self.directionalY.text(),
            'directional_z': self.directionalZ.text(),
            'six_dof_inner_distance': self.sixDoFInner.text(), 'six_dof_outer_distance': self.sixDoFOuter.text(),
            'six_dof_velocity_x': self.sixDoFVelocityX.text(), 'six_dof_velocity_y': self.sixDoFVelocityY.text(),
            'six_dof_velocity_z': self.sixDoFVelocityZ.text(),
            'six_dof_angular_momentum_x': self.sixDoFAngularMomentumX.text(),
            'six_dof_angular_momentum_y': self.sixDoFAngularMomentumY.text(),
            'six_dof_angular_momentum_z': self.sixDoFAngularMomentumZ.text(),
        }

    def apply(self, options):
        """Write the controls into a DynamicMeshAdvancedOptions through the rule the
        command dynamic_mesh.motion_solver.set uses
        (foamflow/commands/dynamic_mesh/rules.apply_motion_solver). Raises
        ValueError (the sentence the page shows) on invalid coefficients."""
        from foamflow.commands.dynamic_mesh import rules
        rules.apply_motion_solver(options, self.values())

    def refreshEnabled(self):
        solver = self.motionSolver.currentData()
        diffusivity = self.diffusivity.currentData()
        usesDirectionalComponent = solver == 'velocityComponentLaplacian'
        self.component.setEnabled(solver in ('velocityComponentLaplacian', 'displacementComponentLaplacian'))
        wraps = diffusivity in ('quadratic', 'exponential')
        base = self.diffusivityBase.currentData()
        self.diffusivityBase.setEnabled(wraps)
        self.diffusivityAlpha.setEnabled(diffusivity == 'exponential')
        self.diffusivityFile.setEnabled(diffusivity == 'file' or (wraps and base == 'file'))
        self.solverCoeffs.setEnabled(solver in FLAT_COEFFS_MOTION_SOLVERS)
        self.frozenPointsZone.setEnabled(
            solver in ('displacementLaplacian', 'displacementComponentLaplacian'))
        self._directionalWidget.setEnabled(
            usesDirectionalComponent or diffusivity in ('directional', 'motionDirectional')
            or (wraps and base in ('directional', 'motionDirectional')))
        isSixDoF = solver == 'sixDoFRigidBodyMotion'
        for widget in (self.sixDoFInner, self.sixDoFOuter,
                       self._sixDoFVelocityWidget, self._sixDoFStateWidget):
            widget.setEnabled(isSixDoF)
