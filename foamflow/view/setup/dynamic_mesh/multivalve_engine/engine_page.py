#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Native editor for the multiValveEngine mover (dynamic-mesh Phase 5-6).

A structured panel that binds to the MultiValveEngine / TopoChanger /
ZonesGenerator models (see foamflow/base/dynamic_mesh/). Patches are entered as
space-separated mesh patch names (engine meshes carry interface/sliding patches
that are not GUI boundary conditions).
"""
import copy

from lxml import etree
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QWidget, QGroupBox, QFormLayout, QVBoxLayout, QHBoxLayout, QLineEdit,
    QComboBox, QPushButton, QTableWidget, QTableWidgetItem, QLabel, QDialog,
    QCheckBox, QHeaderView, QMessageBox, QAbstractItemView,
)

from foamflow.base.xml_helper import Vector
from foamflow_core.pfloat import PFloat
from foamflow.base.dynamic_mesh.mover_multivalve_engine import (
    MultiValveEngine, EngineComponent, MotionLaw, MotionLawType,
)
from foamflow.base.dynamic_mesh.topo_changer import TopoChanger, TopoChangerType
from foamflow.base.dynamic_mesh.zones_generator import ZonesGenerator, GeneratedZone, ZoneShape, ZoneType
from foamflow.view.theming import status_colors
from foamflow.view.widgets.collapsible_group import CollapsibleGroup
from foamflow.base.dynamic_mesh.mesh_sequence import (
    MeshSequence, MeshSequenceEvent, MeshSequenceSourceKind, MeshSequenceBaseMeshPolicy,
    MESH_LOCATION_TIP, mesh_location_text,
)

from .valve_dialog_ui import Ui_ValveDialog


def _vec(parts) -> Vector:
    p = (list(parts) + ['0', '0', '0'])[:3]
    return Vector(PFloat(str(p[0])), PFloat(str(p[1])), PFloat(str(p[2])))


def _axisIssue(text: str, label: str) -> str:
    """AUD-138: movingObject.C:273 uses the axis as the motion direction, so it must be a non-zero vector."""
    try:
        parts = [float(x) for x in text.split()]
    except ValueError:
        return f'{label} must be three numbers.'
    if len(parts) != 3 or not any(parts):
        return f'{label} must be a non-zero vector of three numbers.'
    return ''


def _uniqueValveName(valves) -> str:
    """AUD-122: the first valveN not taken (len+1 repeats a name after a removal)."""
    taken = {v.name for v in valves}
    n = len(valves) + 1
    while f'valve{n}' in taken:
        n += 1
    return f'valve{n}'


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

    def halfFilledRows(self):
        """FA-A33-4: 1-based numbers of rows with one cell filled and the other empty."""
        bad = []
        for r in range(self.table.rowCount()):
            cells = [self.table.item(r, c) for c in (0, 1)]
            filled = [bool(c and c.text().strip()) for c in cells]
            if any(filled) and not all(filled):
                bad.append(r + 1)
        return bad

    def values(self):
        out = []
        for r in range(self.table.rowCount()):
            t = self.table.item(r, 0)
            lift = self.table.item(r, 1)
            if t and lift and t.text().strip() and lift.text().strip():
                out.append((t.text().strip(), lift.text().strip()))
        return out


def _layersDiffer(dialog) -> bool:
    """GW.6-D dynmesh/29: a layer / distance key differs from its v13 default (movingObject.C:276-316:
    maxMotionDistance great, moving / static frozen layer 0, cosineScale 0, travelInterval great)."""
    def nonzero(text):
        text = (text or '').strip()
        if not text:
            return False
        try:
            return float(text) != 0
        except ValueError:
            return True
    return (nonzero(dialog._ui.frozen.text()) or nonzero(dialog._staticFrozen.text())
            or nonzero(dialog._ui.cosine.text()) or bool(dialog._ui.travel.text().strip())
            or bool(dialog._maxMotion.text().strip()))


class ValveDialog(QDialog):
    """Edit one valve (patches + axis + minLift + table lift motion)."""
    def __init__(self, parent, valve: EngineComponent, otherNames=()):
        super().__init__(parent)
        self._ui = Ui_ValveDialog()
        self._ui.setupUi(self)
        self._valve = valve
        self._otherNames = set(otherNames)

        # _LiftTableEditor is a code-built composite; mount it into the .ui placeholder.
        self._liftTable = _LiftTableEditor(self)
        self._ui.liftTableLayout.addWidget(self._liftTable)

        self._ui.name.setText(valve.name)
        self._ui.patches.setText(' '.join(valve.patches))
        self._ui.axis.setText(engine_rules._axis_text(valve.axis))     # Q-DMPHYS-18: blank when none
        self._ui.minLift.setText(str(valve.minLift))
        self._ui.frozen.setText(str(valve.movingFrozenLayerThickness))
        # SMC-045: movingObject.C:278,286 optional keys (blank / 0 = v13 default).
        self._maxMotion = QLineEdit(str(valve.maxMotionDistance), self)
        self._maxMotion.setObjectName('maxMotionDistance')
        self._maxMotion.setPlaceholderText('unlimited (v13 default)')
        self._staticFrozen = QLineEdit(str(valve.staticFrozenLayerThickness), self)
        self._staticFrozen.setObjectName('staticFrozenLayerThickness')
        self._staticFrozen.setPlaceholderText('0 (v13 default)')
        # GW.6-D dynmesh/29: the five layer / distance keys sit in a closed 'Mesh motion layers' section.
        self._ui.meshMotionLayersForm.insertRow(1, 'Static Frozen Layer thickness (m)', self._staticFrozen)
        self._ui.meshMotionLayersForm.insertRow(2, 'Max Motion Distance (m)', self._maxMotion)
        self._ui.travel.setText(str(valve.travelInterval))
        self._ui.cosine.setText(str(valve.cosineScale))
        self._ui.outOfBounds.addItems(['repeat', 'clamp'])
        self._ui.outOfBounds.setCurrentText(valve.motionLaw.outOfBounds)
        self._ui.interp.setText(valve.motionLaw.interpolationScheme)
        self._liftTable.setValues(valve.motionLaw.values)
        self._liftTable.table.setHorizontalHeaderLabels(['crank angle', 'lift'])   # GW.6-D dynmesh/29

        # GW.6-D dynmesh/29: closed Advanced section; it opens by itself when it holds a non-default value.
        self._layersSection = CollapsibleGroup('Mesh motion layers', 'meshMotionLayers', self)
        self._ui.valveDialogLayout.replaceWidget(self._ui.meshMotionLayersFields, self._layersSection)
        self._layersSection.setBodyWidget(self._ui.meshMotionLayersFields)
        self._layersSection.setCollapsed(not _layersDiffer(self))

        self._ui.buttonBox.accepted.connect(self.accept)
        self._ui.buttonBox.rejected.connect(self.reject)

    def issue(self) -> str:
        """AUD-122 / AUD-138: why the valve cannot be accepted ('' = fine)."""
        name = self._ui.name.text().strip()
        if not name:
            return 'A valve needs a name (v13 keys each valve by it).'
        if name in self._otherNames:
            return f'Another valve is already called "{name}"; valve names must be unique.'
        if bad := _axisIssue(self._ui.axis.text(), 'The valve axis'):
            return bad
        if rows := self._liftTable.halfFilledRows():
            return 'Lift table row(s) %s have only one of time and lift filled; fill both or clear the row.' % ', '.join(map(str, rows))
        if len(self._liftTable.values()) < 2:
            return 'The valve lift table needs at least two (time, lift) rows.'
        return _valveFieldIssue(self)  # FA-A06-8

    def accept(self):
        if message := self.issue():
            QMessageBox.warning(self, 'Valve', message)
            return
        super().accept()

    def result_valve(self) -> EngineComponent:
        return EngineComponent(
            name=self._ui.name.text().strip() or 'valve',
            patches=self._ui.patches.text().split(),
            axis=_vec(self._ui.axis.text().split()),
            minLift=self._ui.minLift.text().strip() or '0.01',
            movingFrozenLayerThickness=self._ui.frozen.text().strip() or '0',
            travelInterval=self._ui.travel.text().strip(),  # DF-27
            cosineScale=self._ui.cosine.text().strip(),  # DF-26
            maxMotionDistance=self._maxMotion.text().strip(),
            staticFrozenLayerThickness=self._staticFrozen.text().strip() or '0',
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
        self._pistonAxis = QLineEdit('', pistonGroup)     # Q-DMPHYS-16: blank and required (movingObject.C:273)
        self._pistonAxis.setObjectName('pistonAxis')
        self._pistonLaw = QComboBox(pistonGroup)
        self._pistonLaw.setObjectName('pistonLaw')
        self._pistonLaw.addItem('Crank-Connecting-Rod', MotionLawType.CRANK_CONNECTING_ROD)
        self._pistonLaw.addItem('Table (crank angle → lift)', MotionLawType.TABLE)
        self._conRodLength = QLineEdit('', pistonGroup)   # Q-DMPHYS-16 (crankConnectingRodMotion.C:49)
        self._conRodLength.setObjectName('conRodLength')
        self._stroke = QLineEdit('', pistonGroup)         # Q-DMPHYS-16 (crankConnectingRodMotion.C:50)
        self._stroke.setObjectName('stroke')
        self._pistonTable = _LiftTableEditor(pistonGroup)
        self._pistonFrozen = QLineEdit('0', pistonGroup)
        self._pistonFrozen.setObjectName('pistonFrozen')
        self._pistonTravel = QLineEdit('', pistonGroup)   # DF-27: blank = v13 great
        self._pistonTravel.setObjectName('pistonTravel')
        self._pistonCosine = QLineEdit('', pistonGroup)   # DF-26: blank = v13 0
        self._pistonCosine.setObjectName('pistonCosine')
        self._pistonTravel.setPlaceholderText('unlimited (v13 default)')   # DF-27, movingObject.C:313-316
        self._pistonCosine.setPlaceholderText('0 (v13 default)')   # DF-26, movingObject.C:309-312
        # GG-256: v13 movingObject.C:290-294 reads movingZones / frozenZones
        # (XiFluid/kivaTest: movingZones (pistonBowl); frozenZones (cylinderHead)).
        self._pistonMaxMotion = QLineEdit(pistonGroup)  # SMC-045 movingObject.C:278
        self._pistonMaxMotion.setObjectName('pistonMaxMotion')
        self._pistonMaxMotion.setPlaceholderText('unlimited (v13 great)')
        self._pistonStaticFrozen = QLineEdit('0', pistonGroup)  # SMC-045 movingObject.C:286
        self._pistonStaticFrozen.setObjectName('pistonStaticFrozen')
        self._pistonMovingZones = QLineEdit(pistonGroup)
        self._pistonMovingZones.setObjectName('pistonMovingZones')
        self._pistonMovingZones.setPlaceholderText('e.g. pistonBowl')
        self._pistonMovingZones.setToolTip(
            'movingZones: zones whose points move rigidly with the piston')
        self._pistonFrozenZones = QLineEdit(pistonGroup)
        self._pistonFrozenZones.setObjectName('pistonFrozenZones')
        self._pistonFrozenZones.setPlaceholderText('e.g. cylinderHead')
        self._pistonFrozenZones.setToolTip(
            'frozenZones: zones whose points are held fixed while the piston moves')
        pg.addRow('Patches', self._pistonPatches)
        pg.addRow('Axis (x y z)', self._pistonAxis)
        pg.addRow('Motion Law', self._pistonLaw)
        pg.addRow('Con-Rod Length', self._conRodLength)
        pg.addRow('Stroke', self._stroke)
        pg.addRow('Lift Table', self._pistonTable)
        pg.addRow('Moving Frozen Layer', self._pistonFrozen)
        pg.addRow('Static Frozen Layer', self._pistonStaticFrozen)
        pg.addRow('Max Motion Distance', self._pistonMaxMotion)
        pg.addRow('Travel Interval', self._pistonTravel)
        pg.addRow('Cosine Scale', self._pistonCosine)
        pg.addRow('Moving Zones', self._pistonMovingZones)
        pg.addRow('Frozen Zones', self._pistonFrozenZones)
        layout.addWidget(pistonGroup)
        self._pistonLaw.currentIndexChanged.connect(self._updatePistonLawVisibility)

        # Valves
        valveGroup = QGroupBox('Valves', self)
        vg = QVBoxLayout(valveGroup)
        self._valveTable = QTableWidget(0, 3, valveGroup)
        self._valveTable.setHorizontalHeaderLabels(['Name', 'Patches', 'Min Lift'])
        self._valveTable.setEditTriggers(QAbstractItemView.NoEditTriggers)  # FA-RL2-11: edits go through Edit Valve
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
        self._topoRepeat.setObjectName('engineTopoRepeat')
        self._topoTimeDelta = QLineEdit('1e-6', topoGroup)
        self._topoTimeDelta.setObjectName('engineTopoTimeDelta')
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
        # owner 2026-12-17: no typed root; v13 reads constant/meshes/<time>[/<region>]/polyMesh only
        self._meshSeqLocation = QLabel(mesh_location_text(''), meshSeqGroup)
        self._meshSeqLocation.setObjectName('meshSeqLocation')
        self._meshSeqLocation.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self._meshSeqLocation.setToolTip(MESH_LOCATION_TIP)
        self._meshSeqRegion = self._meshSeqFallbackRegion = ''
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
        msForm.addRow('Mesh Location', self._meshSeqLocation)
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
        self._zoneTable = QTableWidget(0, 9, zoneGroup)
        self._zoneTable.setHorizontalHeaderLabels(
            ['Name', 'Shape', 'Zone Type', 'Point1 (x y z)', 'Point2 (x y z)', 'Radius',
             'Move Update', 'Radius 2', 'Words'])
        from foamflow.view.setup.dynamic_mesh.topology_tools_panel import ZONE_LINE_HELP
        self._zoneTable.horizontalHeaderItem(8).setToolTip(ZONE_LINE_HELP)  # step E zone generators
        self._zoneTable.horizontalHeaderItem(7).setToolTip(
            'truncatedCone only: the radius at Point2 (Radius is the radius at Point1)')
        # GG-257/258: shapes the writer knows (Point1 is a sphere's centre) and
        # the moveUpdate switch (kivaTest ignition: moveUpdate true).
        self._zoneTable.horizontalHeaderItem(1).setToolTip(
            'cylinder | truncatedCone | sphere | box | plane | cylinderHeadPoints | pistonBowlPoints '
            '(cylinderHeadPoints / pistonBowlPoints take no geometry)')
        self._zoneTable.horizontalHeaderItem(6).setToolTip(
            'moveUpdate: re-select the zone as the mesh moves')
        self._zoneTable.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        zg.addWidget(self._zoneTable)
        zbtns = QHBoxLayout()
        addZ = QPushButton('Add Zone', zoneGroup)
        addZ.setObjectName('initAddZ')
        rmZ = QPushButton('Remove Zone', zoneGroup)
        rmZ.setObjectName('initRmZ')
        addZ.clicked.connect(lambda: self._addZoneRow())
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
        valve = EngineComponent(name=_uniqueValveName(self._valves), axis=None,   # Q-DMPHYS-18 (movingObject.C:273)
                                motionLaw=MotionLaw(lawType=MotionLawType.TABLE))
        dlg = ValveDialog(self, valve, otherNames=[v.name for v in self._valves])
        if dlg.exec() == QDialog.Accepted:
            self._valves.append(dlg.result_valve())
            self._refreshValveTable()

    def _editValve(self):
        row = self._valveTable.currentRow()
        if row < 0:
            return
        dlg = ValveDialog(self, self._valves[row],
                          otherNames=[v.name for i, v in enumerate(self._valves) if i != row])
        if dlg.exec() == QDialog.Accepted:
            edited = dlg.result_valve()
            # FA-A33-8: no control sets the zones; keep what the old valve had
            edited.movingZones = list(self._valves[row].movingZones)
            edited.frozenZones = list(self._valves[row].frozenZones)
            self._valves[row] = edited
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
        self._pistonAxis.setText(engine_rules._axis_text(p.axis))     # Q-DMPHYS-16: blank when not stored
        idx = self._pistonLaw.findData(p.motionLaw.lawType)
        self._pistonLaw.setCurrentIndex(max(0, idx))
        self._conRodLength.setText(str(p.motionLaw.conRodLength))
        self._stroke.setText(str(p.motionLaw.stroke))
        self._pistonTable.setValues(p.motionLaw.values)
        self._pistonFrozen.setText(str(p.movingFrozenLayerThickness))
        self._pistonTravel.setText(str(p.travelInterval))
        self._pistonMaxMotion.setText(str(p.maxMotionDistance))
        self._pistonStaticFrozen.setText(str(p.staticFrozenLayerThickness))
        self._pistonCosine.setText(str(p.cosineScale))
        self._pistonMovingZones.setText(' '.join(p.movingZones))
        self._pistonFrozenZones.setText(' '.join(p.frozenZones))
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
            self._zoneTable.setItem(r, 1, QTableWidgetItem(getattr(z.shape, 'value', str(z.shape))))
            self._zoneTable.setItem(r, 2, QTableWidgetItem(getattr(z.zoneType, 'value', str(z.zoneType))))
            self._zoneTable.setItem(r, 3, QTableWidgetItem(' '.join(str(c) for c in z.point1.toFloatList())))
            self._zoneTable.setItem(r, 4, QTableWidgetItem(' '.join(str(c) for c in z.point2.toFloatList())))
            self._zoneTable.setItem(r, 5, QTableWidgetItem(str(z.radius)))
            self._zoneTable.setItem(r, 6, self._moveUpdateItem(z.moveUpdate))
            self._zoneTable.setItem(r, 7, QTableWidgetItem(str(z.radius2)))
            from foamflow.view.setup.dynamic_mesh.topology_tools_panel import _zoneWords
            self._zoneTable.setItem(r, 8, QTableWidgetItem(' '.join(_zoneWords(z))))  # step E
        # AUD-135: what the widgets say as loaded; a build that finds them unchanged leaves the model's
        # own object (with the fields only the Topology Tools panel edits) alone.
        self._baseline = {'topo': self._topoChangerFromWidgets(), 'zones': self._zonesFromWidgets(),
                          'seq': self._meshSequenceFromWidgets()}

    @staticmethod
    def _moveUpdateItem(checked: bool) -> QTableWidgetItem:
        it = QTableWidgetItem()
        it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
        it.setCheckState(Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)
        return it

    def _addZoneRow(self):
        r = self._zoneTable.rowCount()
        self._zoneTable.insertRow(r)
        self._zoneTable.setItem(r, 6, self._moveUpdateItem(False))

    def _pistonMotionLaw(self) -> MotionLaw:
        if self._pistonLaw.currentData() == MotionLawType.CRANK_CONNECTING_ROD:
            return MotionLaw(lawType=MotionLawType.CRANK_CONNECTING_ROD,
                             conRodLength=self._conRodLength.text().strip(),
                             stroke=self._stroke.text().strip())
        return MotionLaw(lawType=MotionLawType.TABLE, values=self._pistonTable.values())

    def validate(self) -> None:
        """AUD-122 / AUD-138 / AUD-110: ValueError (a sentence for the user) for what v13 would reject."""
        if bad := (_axisIssue(self._pistonAxis.text(), 'The piston axis') or _numberIssue(self._pistonMaxMotion.text(), 'Piston Max Motion Distance')):  # FA-A06-8
            raise ValueError(bad)
        if (self._pistonLaw.currentData() == MotionLawType.TABLE
                and len(self._pistonTable.values()) < 2):
            raise ValueError('The piston lift table needs at least two (time, lift) rows.')
        names = [v.name.strip() for v in self._valves]
        if not all(names) or len(set(names)) != len(names):
            raise ValueError('Valve names must be unique and not empty.')
        known = {m.value for m in ZoneShape}
        for r in range(self._zoneTable.rowCount()):
            def cell(c):
                it = self._zoneTable.item(r, c)
                return it.text().strip() if it else ''
            if not cell(0):
                continue
            if cell(1) and cell(1) not in known:
                raise ValueError(f'Generated zone "{cell(0)}": "{cell(1)}" is not a v13 zone shape '
                                 f'({", ".join(sorted(known))}).')
            if cell(2) and cell(2) not in {m.value for m in ZoneType}:
                raise ValueError(f'Generated zone "{cell(0)}": "{cell(2)}" is not a zone type.')
            # step E: the key=value words of the further zone generators (ValueError for a refused word)
            from foamflow.view.setup.dynamic_mesh.topology_tools_panel import _applyZoneWords
            _applyZoneWords(GeneratedZone(name=cell(0), shape=cell(1) or 'cylinder', radius=cell(5) or '0',
                                          radius2=cell(7) or '0'), cell(8).split())

    def buildMultiValveEngine(self) -> MultiValveEngine:
        piston = EngineComponent(
            name='piston',
            patches=self._pistonPatches.text().split(),
            axis=_vec(self._pistonAxis.text().split()),
            motionLaw=self._pistonMotionLaw(),
            movingFrozenLayerThickness=self._pistonFrozen.text().strip() or '0',
            travelInterval=self._pistonTravel.text().strip(),  # DF-27
            cosineScale=self._pistonCosine.text().strip(),  # DF-26
            maxMotionDistance=self._pistonMaxMotion.text().strip(),
            staticFrozenLayerThickness=self._pistonStaticFrozen.text().strip() or '0',
            movingZones=self._pistonMovingZones.text().split(),
            frozenZones=self._pistonFrozenZones.text().split())
        return MultiValveEngine(
            slidingPatches=self._sliding.text().split(),
            linerPatches=self._liner.text().split(),
            piston=piston, valves=list(self._valves))

    @staticmethod
    def _same(a, b) -> bool:
        return etree.tostring(a.toElement()) == etree.tostring(b.toElement())

    def buildTopoChanger(self, existing: TopoChanger | None = None) -> TopoChanger:
        """The topoChanger the page edits. With `existing` (the model's own object) only what the page
        changed since load is written into it: begin, cycle, timesInline, velocityFields and a refiner,
        which only the Topology Tools panel edits, are kept (AUD-135)."""
        built = self._topoChangerFromWidgets()
        base = getattr(self, '_baseline', {}).get('topo')
        if existing is None or base is None:
            return built
        for name in ('timesInclude', 'repeat', 'timeDelta'):
            if getattr(built, name) != getattr(base, name):
                setattr(existing, name, getattr(built, name))
        if built.repeat != base.repeat and str(built.repeat).strip():
            # FA-A39-4: meshToMesh_fvMeshTopoChanger.C:131-135 stops on repeat
            # plus cycle; the Repeat set here replaces a Cycle set elsewhere.
            existing.cycle = ''
        if built.changerType != base.changerType and (
                built.changerType == TopoChangerType.MESH_TO_MESH
                or existing.changerType == TopoChangerType.MESH_TO_MESH):
            existing.changerType = built.changerType
        return existing

    def _topoChangerFromWidgets(self) -> TopoChanger:
        return TopoChanger(
            changerType=TopoChangerType.MESH_TO_MESH if self._topoEnabled.isChecked()
            else TopoChangerType.NONE,
            timesInclude=self._topoTimesInclude.text().strip() or '$FOAM_CASE/constant/meshTimes',
            repeat=self._topoRepeat.text().strip(),
            timeDelta=self._topoTimeDelta.text().strip() or '1e-6')

    def buildZonesGenerator(self, existing: ZonesGenerator | None = None) -> ZonesGenerator:
        built = self._zonesFromWidgets()
        base = getattr(self, '_baseline', {}).get('zones')
        if existing is None or base is None:
            return built
        if self._same(built, base):
            return existing   # the table was not touched: the Topology Tools panel's zones stay
        built.target = existing.target
        return built

    def _zonesFromWidgets(self) -> ZonesGenerator:
        zones = []
        for r in range(self._zoneTable.rowCount()):
            def cell(c, default=''):
                it = self._zoneTable.item(r, c)
                return it.text().strip() if it else default
            name = cell(0)
            if not name:
                continue
            mu = self._zoneTable.item(r, 6)
            zones.append(GeneratedZone(
                moveUpdate=bool(mu is not None and mu.checkState() == Qt.CheckState.Checked),
                name=name,
                shape=cell(1, 'cylinder') or 'cylinder',
                zoneType=cell(2, 'cell') or 'cell',
                point1=_vec(cell(3).split()),
                point2=_vec(cell(4).split()),
                radius=cell(5, '0') or '0',
                radius2=cell(7, '0') or '0'))
            from foamflow.view.setup.dynamic_mesh.topology_tools_panel import _applyZoneWords
            _applyZoneWords(zones[-1], cell(8).split(), check=False)  # step E words; validate() checks them
        return ZonesGenerator(zones=zones)

    def _loadMeshSequence(self, meshSequence: MeshSequence):
        self._meshSeqEnabled.setChecked(meshSequence.enabled)
        self._meshSeqSourceKind.setCurrentIndex(
            max(0, self._meshSeqSourceKind.findData(meshSequence.sourceKind)))
        self._meshSeqRegion = meshSequence.region
        self._refreshMeshLocation()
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

    def buildMeshSequence(self, existing: MeshSequence | None = None) -> MeshSequence:
        built = self._meshSequenceFromWidgets()
        base = getattr(self, '_baseline', {}).get('seq')
        if existing is None or base is None:
            return built
        if self._same(built, base):
            return existing   # untouched here: keep what the Topology Tools panel wrote (and the unticked state)
        # fields this page does not show come from the model's object
        built.region, built.labelFormat = existing.region, existing.labelFormat
        built.repeat, built.timeDelta = existing.repeat, existing.timeDelta
        old = {(e.userTime, e.timeName): e for e in existing.events}
        for i, event in enumerate(built.events):
            kept = old.get((event.userTime, event.timeName))
            if kept is not None:
                event.generatedRecipeId, event.crankAngle = kept.generatedRecipeId, kept.crankAngle
        return built

    def _meshSequenceFromWidgets(self) -> MeshSequence:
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
            meshTimesTarget=self._meshSeqTimesTarget.text().strip(),
            baseMeshPolicy=self._meshSeqBasePolicy.currentData() or MeshSequenceBaseMeshPolicy.NONE,
            selectedBaseTime=self._meshSeqSelectedBase.text().strip(),
            events=events)


def _numberIssue(text, label):
    """FA-A06-8: maxMotionDistance is a scalar (movingObject.C:276-278); blank keeps the v13 default."""
    text = (text or '').strip()
    if not text:
        return ''
    try:
        float(text)
    except (ValueError, OverflowError):
        return f'{label} must be a number (got "{text}").'
    return ''


#: FA-A06-8: the interpolationWeights types a Function1 table accepts (Table.C:155-160):
#: linearInterpolationWeights.H:61, splineInterpolationWeights.H:62, stepInterpolationWeights.H:64
TABLE_INTERPOLATION_SCHEMES = ('linear', 'spline', 'step')


def _valveFieldIssue(dialog):
    """FA-A06-8: the valve's Max Motion Distance is a number and its lift-table interpolation a v13 scheme."""
    if bad := _numberIssue(dialog._maxMotion.text(), 'Valve Max Motion Distance'):
        return bad
    scheme = dialog._ui.interp.text().strip()
    if scheme and scheme not in TABLE_INTERPOLATION_SCHEMES:
        return (f'Valve interpolation "{scheme}" is not a table interpolation scheme '
                f'({", ".join(TABLE_INTERPOLATION_SCHEMES)}).')
    return ''


# ---------------------------------------------------------------------------
# S5-2: the page and its Valve dialog hand their values to the command rules
# (foamflow/commands/dynamic_mesh/engine_rules.py, commands dynamic_mesh.engine.*);
# the methods above stay as written and are kept as ``__wrapped__``.
from foamflow.commands.dynamic_mesh import engine_rules  # noqa: E402


def _cellTexts(table, width, checkColumn=None):
    rows = []
    for r in range(table.rowCount()):
        row = []
        for c in range(width):
            it = table.item(r, c)
            if c == checkColumn:
                row.append(bool(it is not None and it.checkState() == Qt.CheckState.Checked))
            else:
                row.append(it.text() if it else '')
        rows.append(row)
    return rows


def _valveDialogValues(self):
    """The Valve dialog as the plain dict of dynamic_mesh.engine.valve.check (texts as typed)."""
    ui = self._ui
    return {'name': ui.name.text(), 'patches': ui.patches.text(), 'axis': ui.axis.text(),
            'min_lift': ui.minLift.text(), 'frozen': ui.frozen.text(), 'static_frozen': self._staticFrozen.text(),
            'max_motion': self._maxMotion.text(), 'travel': ui.travel.text(), 'cosine': ui.cosine.text(),
            'out_of_bounds': ui.outOfBounds.currentText(), 'interp': ui.interp.text(),
            'rows': _cellTexts(self._liftTable.table, 2), 'moving_zones': [], 'frozen_zones': []}


def _valveIssueByRule(self) -> str:
    return engine_rules.valve_issue(self.values(), self._otherNames)


def _resultValveByRule(self) -> EngineComponent:
    return engine_rules.build_valve(self.values())


def _pageValues(self):
    """The engine page as the plain dict of dynamic_mesh.engine.set (texts as typed)."""
    def data(combo, default):
        value = combo.currentData()
        return getattr(value, 'value', value) or default
    out = {key: getattr(self, name).text() for key, name in (
        ('sliding', '_sliding'), ('liner', '_liner'), ('piston_patches', '_pistonPatches'),
        ('piston_axis', '_pistonAxis'), ('con_rod_length', '_conRodLength'), ('stroke', '_stroke'),
        ('piston_frozen', '_pistonFrozen'), ('piston_static_frozen', '_pistonStaticFrozen'),
        ('piston_max_motion', '_pistonMaxMotion'), ('piston_travel', '_pistonTravel'),
        ('piston_cosine', '_pistonCosine'), ('piston_moving_zones', '_pistonMovingZones'),
        ('piston_frozen_zones', '_pistonFrozenZones'), ('topo_times_include', '_topoTimesInclude'),
        ('topo_repeat', '_topoRepeat'), ('topo_time_delta', '_topoTimeDelta'),
        ('mesh_sequence_times_target', '_meshSeqTimesTarget'),
        ('mesh_sequence_selected_base', '_meshSeqSelectedBase'))}
    out.update({
        'piston_law': data(self._pistonLaw, MotionLawType.TABLE.value),
        'piston_rows': _cellTexts(self._pistonTable.table, 2),
        'valves': [engine_rules.valve_values(v, as_stored=True) for v in self._valves],
        'topo_enabled': self._topoEnabled.isChecked(),
        'mesh_sequence_enabled': self._meshSeqEnabled.isChecked(),
        'mesh_sequence_source': data(self._meshSeqSourceKind, MeshSequenceSourceKind.IMPORTED.value),
        'mesh_sequence_base_policy': data(self._meshSeqBasePolicy, MeshSequenceBaseMeshPolicy.NONE.value),
        'mesh_sequence_events': _cellTexts(self._meshSeqTable, 5),
        'zones': _cellTexts(self._zoneTable, 9, checkColumn=6),
    })
    return out


def _addValveByRule(self):
    dlg = ValveDialog(self, engine_rules.new_valve(self._valves), otherNames=[v.name for v in self._valves])
    if dlg.exec() == QDialog.Accepted:
        self._valves.append(dlg.result_valve())
        self._refreshValveTable()


def _editValveByRule(self):
    row = self._valveTable.currentRow()
    if row < 0:
        return
    dlg = ValveDialog(self, self._valves[row],
                      otherNames=[v.name for i, v in enumerate(self._valves) if i != row])
    if dlg.exec() == QDialog.Accepted:
        self._valves[row] = engine_rules.edited_valve(self._valves[row], dlg.result_valve())  # FA-A33-8
        self._refreshValveTable()


def _pageRuleValues(self):
    return engine_rules.page_values(self.values())


def _validateByRule(self) -> None:
    engine_rules.validate_engine(_pageRuleValues(self))


def _buildMultiValveEngineByRule(self) -> MultiValveEngine:
    return engine_rules.build_engine(_pageRuleValues(self), self._valves)


def _baselineOf(self, part):
    return getattr(self, '_baseline', {}).get(part)


def _buildTopoChangerByRule(self, existing: TopoChanger | None = None) -> TopoChanger:
    return engine_rules.merge_topo(existing, self._topoChangerFromWidgets(), _baselineOf(self, 'topo'))


def _buildZonesGeneratorByRule(self, existing: ZonesGenerator | None = None) -> ZonesGenerator:
    return engine_rules.merge_zones(existing, self._zonesFromWidgets(), _baselineOf(self, 'zones'))


def _buildMeshSequenceByRule(self, existing: MeshSequence | None = None) -> MeshSequence:
    return engine_rules.merge_sequence(existing, self._meshSequenceFromWidgets(), _baselineOf(self, 'seq'))


def _topoChangerByRule(self) -> TopoChanger:
    return engine_rules.topo_from(_pageRuleValues(self))


def _zonesByRule(self) -> ZonesGenerator:
    return engine_rules.zones_from(_pageRuleValues(self))


def _meshSequenceByRule(self) -> MeshSequence:
    return engine_rules.sequence_from(_pageRuleValues(self))


def _pistonMotionLawByRule(self) -> MotionLaw:
    return engine_rules.piston_law(_pageRuleValues(self))


def _rebind(cls, name, fn):
    fn.__wrapped__ = getattr(cls, name)
    setattr(cls, name, fn)


_valveDialogValues.__name__ = _pageValues.__name__ = 'values'
ValveDialog.values = _valveDialogValues
MultiValveEnginePage.values = _pageValues
_rebind(ValveDialog, 'issue', _valveIssueByRule)
_rebind(ValveDialog, 'result_valve', _resultValveByRule)
for _name, _fn in (('_addValve', _addValveByRule), ('_editValve', _editValveByRule),
                   ('validate', _validateByRule), ('buildMultiValveEngine', _buildMultiValveEngineByRule),
                   ('buildTopoChanger', _buildTopoChangerByRule),
                   ('buildZonesGenerator', _buildZonesGeneratorByRule),
                   ('buildMeshSequence', _buildMeshSequenceByRule),
                   ('_topoChangerFromWidgets', _topoChangerByRule), ('_zonesFromWidgets', _zonesByRule),
                   ('_meshSequenceFromWidgets', _meshSequenceByRule), ('_pistonMotionLaw', _pistonMotionLawByRule)):
    _rebind(MultiValveEnginePage, _name, _fn)

_vec = engine_rules._vec
_axisIssue = engine_rules.axis_issue
_numberIssue = engine_rules.number_issue
_uniqueValveName = engine_rules.unique_valve_name
TABLE_INTERPOLATION_SCHEMES = engine_rules.TABLE_INTERPOLATION_SCHEMES


# owner 2026-12-17 (lane r1119-f): the meshToMesh "Target Mesh Root" box is gone; the page shows, read-only,
# where v13 reads the meshes: constant/meshes/<time>[/<region>]/polyMesh (mesh_sequence.mesh_location_text).
def _setMeshRegion(self, region: str = ''):
    """The region the Dynamic Mesh page edits ('' = single region / the root motion)."""
    self._meshSeqFallbackRegion = region or ''
    self._refreshMeshLocation()


def _refreshMeshLocation(self):
    self._meshSeqLocation.setText(mesh_location_text(self._meshSeqRegion or self._meshSeqFallbackRegion))


MultiValveEnginePage.setMeshRegion = _setMeshRegion
MultiValveEnginePage._refreshMeshLocation = _refreshMeshLocation
