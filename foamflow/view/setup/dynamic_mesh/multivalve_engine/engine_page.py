#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Native editor for the multiValveEngine mover (dynamic-mesh Phase 5-6).

A structured panel that binds to the MultiValveEngine / TopoChanger /
ZonesGenerator models (see foamflow/base/dynamic_mesh/). Patches are entered as
space-separated mesh patch names (engine meshes carry interface/sliding patches
that are not GUI boundary conditions).
"""
from PySide6.QtWidgets import (
    QWidget, QGroupBox, QFormLayout, QVBoxLayout, QHBoxLayout, QLineEdit,
    QComboBox, QPushButton, QTableWidget, QTableWidgetItem, QLabel, QDialog,
    QCheckBox, QHeaderView,
)

from foamflow.base.xml_helper import Vector
from foamflow_core.pfloat import PFloat
from foamflow.base.dynamic_mesh.mover_multivalve_engine import (
    MultiValveEngine, EngineComponent, MotionLaw, MotionLawType,
)
from foamflow.base.dynamic_mesh.topo_changer import TopoChanger, TopoChangerType
from foamflow.base.dynamic_mesh.zones_generator import ZonesGenerator, GeneratedZone
from foamflow.view.theming import status_colors
from foamflow.base.dynamic_mesh.mesh_sequence import (
    MeshSequence, MeshSequenceEvent, MeshSequenceSourceKind, MeshSequenceBaseMeshPolicy,
)

from .valve_dialog_ui import Ui_ValveDialog


def _vec(parts) -> Vector:
    p = (list(parts) + ['0', '0', '0'])[:3]
    return Vector(PFloat(str(p[0])), PFloat(str(p[1])), PFloat(str(p[2])))


class _LiftTableEditor(QWidget):
    """Two-column (time, lift) table with add/remove — reused for valve motion."""
    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.table = QTableWidget(0, 2, self)
        self.table.setHorizontalHeaderLabels(['time', 'lift'])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        layout.addWidget(self.table)
        btns = QHBoxLayout()
        addBtn = QPushButton('Add Row', self)
        addBtn.setObjectName('initAddBtn')
        rmBtn = QPushButton('Remove Row', self)
        rmBtn.setObjectName('initRmBtn')
        addBtn.clicked.connect(lambda: self.table.insertRow(self.table.rowCount()))
        rmBtn.clicked.connect(lambda: self.table.removeRow(self.table.currentRow())
                              if self.table.currentRow() >= 0 else None)
        btns.addWidget(addBtn)
        btns.addWidget(rmBtn)
        btns.addStretch()
        layout.addLayout(btns)

    def setValues(self, values):
        self.table.setRowCount(0)
        for t, lift in values:
            r = self.table.rowCount()
            self.table.insertRow(r)
            self.table.setItem(r, 0, QTableWidgetItem(str(t)))
            self.table.setItem(r, 1, QTableWidgetItem(str(lift)))

    def values(self):
        out = []
        for r in range(self.table.rowCount()):
            t = self.table.item(r, 0)
            lift = self.table.item(r, 1)
            if t and lift and t.text().strip() and lift.text().strip():
                out.append((t.text().strip(), lift.text().strip()))
        return out


class ValveDialog(QDialog):
    """Edit one valve (patches + axis + minLift + table lift motion)."""
    def __init__(self, parent, valve: EngineComponent):
        super().__init__(parent)
        self._ui = Ui_ValveDialog()
        self._ui.setupUi(self)
        self._valve = valve

        # _LiftTableEditor is a code-built composite; mount it into the .ui placeholder.
        self._liftTable = _LiftTableEditor(self)
        self._ui.liftTableLayout.addWidget(self._liftTable)

        self._ui.name.setText(valve.name)
        self._ui.patches.setText(' '.join(valve.patches))
        self._ui.axis.setText(' '.join(str(c) for c in valve.axis.toFloatList()))
        self._ui.minLift.setText(str(valve.minLift))
        self._ui.frozen.setText(str(valve.movingFrozenLayerThickness))
        self._ui.travel.setText(str(valve.travelInterval))
        self._ui.cosine.setText(str(valve.cosineScale))
        self._ui.outOfBounds.addItems(['repeat', 'clamp'])
        self._ui.outOfBounds.setCurrentText(valve.motionLaw.outOfBounds)
        self._ui.interp.setText(valve.motionLaw.interpolationScheme)
        self._liftTable.setValues(valve.motionLaw.values)

        self._ui.buttonBox.accepted.connect(self.accept)
        self._ui.buttonBox.rejected.connect(self.reject)

    def result_valve(self) -> EngineComponent:
        return EngineComponent(
            name=self._ui.name.text().strip() or 'valve',
            patches=self._ui.patches.text().split(),
            axis=_vec(self._ui.axis.text().split()),
            minLift=self._ui.minLift.text().strip() or '0.01',
            movingFrozenLayerThickness=self._ui.frozen.text().strip() or '0',
            travelInterval=self._ui.travel.text().strip() or '0.1',
            cosineScale=self._ui.cosine.text().strip() or '1',
            motionLaw=MotionLaw(
                lawType=MotionLawType.TABLE,
                values=self._liftTable.values(),
                outOfBounds=self._ui.outOfBounds.currentText(),
                interpolationScheme=self._ui.interp.text().strip() or 'linear'))


class MultiValveEnginePage(QWidget):
    """Editor bound to MultiValveEngine + TopoChanger + ZonesGenerator."""
    def __init__(self, parent=None):
        super().__init__(parent)
        self._valves = []     # list[EngineComponent]
        self._dialog = None
        layout = QVBoxLayout(self)

        # Sliding / liner patches
        patchGroup = QGroupBox('Sliding & Liner Patches', self)
        pf = QFormLayout(patchGroup)
        self._sliding = QLineEdit(patchGroup)
        self._sliding.setObjectName('sliding')
        self._liner = QLineEdit(patchGroup)
        self._liner.setObjectName('liner')
        pf.addRow('Sliding Patches', self._sliding)
        pf.addRow('Liner Patches', self._liner)
        layout.addWidget(patchGroup)

        # Piston
        pistonGroup = QGroupBox('Piston', self)
        pg = QFormLayout(pistonGroup)
        self._pistonPatches = QLineEdit(pistonGroup)
        self._pistonPatches.setObjectName('pistonPatches')
        self._pistonAxis = QLineEdit('0 0 1', pistonGroup)
        self._pistonAxis.setObjectName('pistonAxis')
        self._pistonLaw = QComboBox(pistonGroup)
        self._pistonLaw.setObjectName('pistonLaw')
        self._pistonLaw.addItem('Crank-Connecting-Rod', MotionLawType.CRANK_CONNECTING_ROD)
        self._pistonLaw.addItem('Table (crank angle → lift)', MotionLawType.TABLE)
        self._conRodLength = QLineEdit('1000', pistonGroup)
        self._conRodLength.setObjectName('conRodLength')
        self._stroke = QLineEdit('1', pistonGroup)
        self._stroke.setObjectName('stroke')
        self._pistonTable = _LiftTableEditor(pistonGroup)
        self._pistonFrozen = QLineEdit('0', pistonGroup)
        self._pistonFrozen.setObjectName('pistonFrozen')
        self._pistonTravel = QLineEdit('0.1', pistonGroup)
        self._pistonTravel.setObjectName('pistonTravel')
        self._pistonCosine = QLineEdit('1', pistonGroup)
        self._pistonCosine.setObjectName('pistonCosine')
        pg.addRow('Patches', self._pistonPatches)
        pg.addRow('Axis (x y z)', self._pistonAxis)
        pg.addRow('Motion Law', self._pistonLaw)
        pg.addRow('Con-Rod Length', self._conRodLength)
        pg.addRow('Stroke', self._stroke)
        pg.addRow('Lift Table', self._pistonTable)
        pg.addRow('Moving Frozen Layer', self._pistonFrozen)
        pg.addRow('Travel Interval', self._pistonTravel)
        pg.addRow('Cosine Scale', self._pistonCosine)
        layout.addWidget(pistonGroup)
        self._pistonLaw.currentIndexChanged.connect(self._updatePistonLawVisibility)

        # Valves
        valveGroup = QGroupBox('Valves', self)
        vg = QVBoxLayout(valveGroup)
        self._valveTable = QTableWidget(0, 3, valveGroup)
        self._valveTable.setHorizontalHeaderLabels(['Name', 'Patches', 'Min Lift'])
        self._valveTable.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self._valveTable.itemDoubleClicked.connect(lambda *_: self._editValve())
        vg.addWidget(self._valveTable)
        vbtns = QHBoxLayout()
        addV = QPushButton('Add Valve', valveGroup)
        addV.setObjectName('initAddV')
        editV = QPushButton('Edit Valve', valveGroup)
        editV.setObjectName('initEditV')
        rmV = QPushButton('Remove Valve', valveGroup)
        rmV.setObjectName('initRmV')
        addV.clicked.connect(self._addValve)
        editV.clicked.connect(self._editValve)
        rmV.clicked.connect(self._removeValve)
        for b in (addV, editV, rmV):
            vbtns.addWidget(b)
        vbtns.addStretch()
        vg.addLayout(vbtns)
        layout.addWidget(valveGroup)

        # topoChanger
        topoGroup = QGroupBox('Topology Changer (meshToMesh)', self)
        tg = QFormLayout(topoGroup)
        self._topoEnabled = QCheckBox('Enable meshToMesh remapping at valve events', topoGroup)
        self._topoEnabled.setObjectName('topoEnabled')
        self._topoTimesInclude = QLineEdit('$FOAM_CASE/constant/meshTimes', topoGroup)
        self._topoTimesInclude.setObjectName('topoTimesInclude')
        self._topoRepeat = QLineEdit('720', topoGroup)
        self._topoRepeat.setObjectName('topoRepeat')
        self._topoTimeDelta = QLineEdit('1e-6', topoGroup)
        self._topoTimeDelta.setObjectName('topoTimeDelta')
        tg.addRow(self._topoEnabled)
        tg.addRow('Times #include', self._topoTimesInclude)
        tg.addRow('Repeat', self._topoRepeat)
        tg.addRow('Time Delta', self._topoTimeDelta)
        note = QLabel('Per-event meshes (constant/meshTimes + generated meshes) are produced '
                      'by mesh prep, not the GUI.', topoGroup)
        note.setWordWrap(True)
        note.setStyleSheet(f'color: {status_colors.muted()}; font-size: 11px;')
        tg.addRow(note)
        layout.addWidget(topoGroup)

        # mesh sequence
        meshSeqGroup = QGroupBox('Mesh Sequence (meshToMesh assets)', self)
        msg = QVBoxLayout(meshSeqGroup)
        msForm = QFormLayout()
        self._meshSeqEnabled = QCheckBox('Register mesh sequence for meshToMesh', meshSeqGroup)
        self._meshSeqEnabled.setObjectName('meshSeqEnabled')
        self._meshSeqSourceKind = QComboBox(meshSeqGroup)
        self._meshSeqSourceKind.setObjectName('meshSeqSourceKind')
        self._meshSeqSourceKind.addItem('Imported', MeshSequenceSourceKind.IMPORTED)
        self._meshSeqSourceKind.addItem('Generated', MeshSequenceSourceKind.GENERATED)
        self._meshSeqTargetRoot = QLineEdit('', meshSeqGroup)
        self._meshSeqTargetRoot.setObjectName('meshSeqTargetRoot')
        self._meshSeqTimesTarget = QLineEdit('', meshSeqGroup)
        self._meshSeqTimesTarget.setObjectName('meshSeqTimesTarget')
        self._meshSeqBasePolicy = QComboBox(meshSeqGroup)
        self._meshSeqBasePolicy.setObjectName('meshSeqBasePolicy')
        self._meshSeqBasePolicy.addItem('None', MeshSequenceBaseMeshPolicy.NONE)
        self._meshSeqBasePolicy.addItem('Copy first event', MeshSequenceBaseMeshPolicy.COPY_FIRST)
        self._meshSeqBasePolicy.addItem('Copy selected event', MeshSequenceBaseMeshPolicy.SELECTED_EVENT)
        self._meshSeqSelectedBase = QLineEdit('', meshSeqGroup)
        self._meshSeqSelectedBase.setObjectName('meshSeqSelectedBase')
        msForm.addRow(self._meshSeqEnabled)
        msForm.addRow('Source Kind', self._meshSeqSourceKind)
        msForm.addRow('Target Mesh Root', self._meshSeqTargetRoot)
        msForm.addRow('meshTimes Target', self._meshSeqTimesTarget)
        msForm.addRow('Base Mesh Policy', self._meshSeqBasePolicy)
        msForm.addRow('Selected Base Time', self._meshSeqSelectedBase)
        msg.addLayout(msForm)
        self._meshSeqTable = QTableWidget(0, 5, meshSeqGroup)
        self._meshSeqTable.setHorizontalHeaderLabels(
            ['User Time', 'Time Name', 'Source Mesh / polyMesh', 'Status', 'Notes'])
        self._meshSeqTable.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        msg.addWidget(self._meshSeqTable)
        msBtns = QHBoxLayout()
        addMs = QPushButton('Add Event', meshSeqGroup)
        addMs.setObjectName('initAddMs')
        rmMs = QPushButton('Remove Event', meshSeqGroup)
        rmMs.setObjectName('initRmMs')
        addMs.clicked.connect(lambda: self._meshSeqTable.insertRow(self._meshSeqTable.rowCount()))
        rmMs.clicked.connect(lambda: self._meshSeqTable.removeRow(self._meshSeqTable.currentRow())
                             if self._meshSeqTable.currentRow() >= 0 else None)
        msBtns.addWidget(addMs)
        msBtns.addWidget(rmMs)
        msBtns.addStretch()
        msg.addLayout(msBtns)
        layout.addWidget(meshSeqGroup)

        # zonesGenerator
        zoneGroup = QGroupBox('Generated Zones (constant/zonesGenerator)', self)
        zg = QVBoxLayout(zoneGroup)
        self._zoneTable = QTableWidget(0, 6, zoneGroup)
        self._zoneTable.setHorizontalHeaderLabels(
            ['Name', 'Shape', 'Zone Type', 'Point1 (x y z)', 'Point2 (x y z)', 'Radius'])
        self._zoneTable.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        zg.addWidget(self._zoneTable)
        zbtns = QHBoxLayout()
        addZ = QPushButton('Add Zone', zoneGroup)
        addZ.setObjectName('initAddZ')
        rmZ = QPushButton('Remove Zone', zoneGroup)
        rmZ.setObjectName('initRmZ')
        addZ.clicked.connect(lambda: self._zoneTable.insertRow(self._zoneTable.rowCount()))
        rmZ.clicked.connect(lambda: self._zoneTable.removeRow(self._zoneTable.currentRow())
                            if self._zoneTable.currentRow() >= 0 else None)
        zbtns.addWidget(addZ)
        zbtns.addWidget(rmZ)
        zbtns.addStretch()
        zg.addLayout(zbtns)
        layout.addWidget(zoneGroup)
        layout.addStretch()

    # ── valves ──
    def _refreshValveTable(self):
        self._valveTable.setRowCount(len(self._valves))
        for r, v in enumerate(self._valves):
            self._valveTable.setItem(r, 0, QTableWidgetItem(v.name))
            self._valveTable.setItem(r, 1, QTableWidgetItem(' '.join(v.patches)))
            self._valveTable.setItem(r, 2, QTableWidgetItem(str(v.minLift)))

    def _addValve(self):
        valve = EngineComponent(name=f'valve{len(self._valves) + 1}', axis=_vec(['0', '0', '1']),
                                motionLaw=MotionLaw(lawType=MotionLawType.TABLE))
        dlg = ValveDialog(self, valve)
        if dlg.exec() == QDialog.Accepted:
            self._valves.append(dlg.result_valve())
            self._refreshValveTable()

    def _editValve(self):
        row = self._valveTable.currentRow()
        if row < 0:
            return
        dlg = ValveDialog(self, self._valves[row])
        if dlg.exec() == QDialog.Accepted:
            self._valves[row] = dlg.result_valve()
            self._refreshValveTable()

    def _removeValve(self):
        row = self._valveTable.currentRow()
        if row >= 0:
            del self._valves[row]
            self._refreshValveTable()

    def _updatePistonLawVisibility(self):
        is_crank = self._pistonLaw.currentData() == MotionLawType.CRANK_CONNECTING_ROD
        self._conRodLength.setEnabled(is_crank)
        self._stroke.setEnabled(is_crank)
        self._pistonTable.setEnabled(not is_crank)

    # ── load / save ──
    def load(self, mve: MultiValveEngine, topo: TopoChanger, zones: ZonesGenerator,
             meshSequence: MeshSequence | None = None):
        self._sliding.setText(' '.join(mve.slidingPatches))
        self._liner.setText(' '.join(mve.linerPatches))
        p = mve.piston
        self._pistonPatches.setText(' '.join(p.patches))
        self._pistonAxis.setText(' '.join(str(c) for c in p.axis.toFloatList()))
        idx = self._pistonLaw.findData(p.motionLaw.lawType)
        self._pistonLaw.setCurrentIndex(max(0, idx))
        self._conRodLength.setText(str(p.motionLaw.conRodLength))
        self._stroke.setText(str(p.motionLaw.stroke))
        self._pistonTable.setValues(p.motionLaw.values)
        self._pistonFrozen.setText(str(p.movingFrozenLayerThickness))
        self._pistonTravel.setText(str(p.travelInterval))
        self._pistonCosine.setText(str(p.cosineScale))
        self._updatePistonLawVisibility()

        self._valves = list(mve.valves)
        self._refreshValveTable()

        self._topoEnabled.setChecked(topo.changerType == TopoChangerType.MESH_TO_MESH)
        self._topoTimesInclude.setText(topo.timesInclude)
        self._topoRepeat.setText(str(topo.repeat))
        self._topoTimeDelta.setText(str(topo.timeDelta))

        self._loadMeshSequence(meshSequence or MeshSequence())

        self._zoneTable.setRowCount(len(zones.zones))
        for r, z in enumerate(zones.zones):
            self._zoneTable.setItem(r, 0, QTableWidgetItem(z.name))
            self._zoneTable.setItem(r, 1, QTableWidgetItem(z.shape))
            self._zoneTable.setItem(r, 2, QTableWidgetItem(z.zoneType))
            self._zoneTable.setItem(r, 3, QTableWidgetItem(' '.join(str(c) for c in z.point1.toFloatList())))
            self._zoneTable.setItem(r, 4, QTableWidgetItem(' '.join(str(c) for c in z.point2.toFloatList())))
            self._zoneTable.setItem(r, 5, QTableWidgetItem(str(z.radius)))

    def _pistonMotionLaw(self) -> MotionLaw:
        if self._pistonLaw.currentData() == MotionLawType.CRANK_CONNECTING_ROD:
            return MotionLaw(lawType=MotionLawType.CRANK_CONNECTING_ROD,
                             conRodLength=self._conRodLength.text().strip() or '1000',
                             stroke=self._stroke.text().strip() or '1')
        return MotionLaw(lawType=MotionLawType.TABLE, values=self._pistonTable.values())

    def buildMultiValveEngine(self) -> MultiValveEngine:
        piston = EngineComponent(
            name='piston',
            patches=self._pistonPatches.text().split(),
            axis=_vec(self._pistonAxis.text().split()),
            motionLaw=self._pistonMotionLaw(),
            movingFrozenLayerThickness=self._pistonFrozen.text().strip() or '0',
            travelInterval=self._pistonTravel.text().strip() or '0.1',
            cosineScale=self._pistonCosine.text().strip() or '1')
        return MultiValveEngine(
            slidingPatches=self._sliding.text().split(),
            linerPatches=self._liner.text().split(),
            piston=piston, valves=list(self._valves))

    def buildTopoChanger(self) -> TopoChanger:
        return TopoChanger(
            changerType=TopoChangerType.MESH_TO_MESH if self._topoEnabled.isChecked()
            else TopoChangerType.NONE,
            timesInclude=self._topoTimesInclude.text().strip() or '$FOAM_CASE/constant/meshTimes',
            repeat=self._topoRepeat.text().strip(),
            timeDelta=self._topoTimeDelta.text().strip() or '1e-6')

    def buildZonesGenerator(self) -> ZonesGenerator:
        zones = []
        for r in range(self._zoneTable.rowCount()):
            def cell(c, default=''):
                it = self._zoneTable.item(r, c)
                return it.text().strip() if it else default
            name = cell(0)
            if not name:
                continue
            zones.append(GeneratedZone(
                name=name,
                shape=cell(1, 'cylinder') or 'cylinder',
                zoneType=cell(2, 'cell') or 'cell',
                point1=_vec(cell(3).split()),
                point2=_vec(cell(4).split()),
                radius=cell(5, '0') or '0'))
        return ZonesGenerator(zones=zones)

    def _loadMeshSequence(self, meshSequence: MeshSequence):
        self._meshSeqEnabled.setChecked(meshSequence.enabled)
        self._meshSeqSourceKind.setCurrentIndex(
            max(0, self._meshSeqSourceKind.findData(meshSequence.sourceKind)))
        self._meshSeqTargetRoot.setText(meshSequence.targetRoot)
        self._meshSeqTimesTarget.setText(meshSequence.meshTimesTarget)
        self._meshSeqBasePolicy.setCurrentIndex(
            max(0, self._meshSeqBasePolicy.findData(meshSequence.baseMeshPolicy)))
        self._meshSeqSelectedBase.setText(meshSequence.selectedBaseTime)
        self._meshSeqTable.setRowCount(len(meshSequence.events))
        for r, event in enumerate(meshSequence.events):
            self._meshSeqTable.setItem(r, 0, QTableWidgetItem(event.userTime))
            self._meshSeqTable.setItem(r, 1, QTableWidgetItem(event.timeName))
            self._meshSeqTable.setItem(r, 2, QTableWidgetItem(event.sourcePath))
            self._meshSeqTable.setItem(r, 3, QTableWidgetItem(event.validationStatus))
            self._meshSeqTable.setItem(r, 4, QTableWidgetItem(event.notes))

    def buildMeshSequence(self) -> MeshSequence:
        events = []
        for r in range(self._meshSeqTable.rowCount()):
            def cell(c, default=''):
                it = self._meshSeqTable.item(r, c)
                return it.text().strip() if it else default
            userTime = cell(0)
            timeName = cell(1)
            sourcePath = cell(2)
            if not (userTime or timeName or sourcePath):
                continue
            events.append(MeshSequenceEvent(
                userTime=userTime,
                timeName=timeName,
                sourcePath=sourcePath,
                validationStatus=cell(3),
                notes=cell(4)))
        return MeshSequence(
            enabled=self._meshSeqEnabled.isChecked(),
            sourceKind=self._meshSeqSourceKind.currentData() or MeshSequenceSourceKind.IMPORTED,
            targetRoot=self._meshSeqTargetRoot.text().strip(),
            meshTimesTarget=self._meshSeqTimesTarget.text().strip(),
            baseMeshPolicy=self._meshSeqBasePolicy.currentData() or MeshSequenceBaseMeshPolicy.NONE,
            selectedBaseTime=self._meshSeqSelectedBase.text().strip(),
            events=events)
