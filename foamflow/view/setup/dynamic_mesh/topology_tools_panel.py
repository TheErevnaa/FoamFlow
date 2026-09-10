# -*- coding: utf-8 -*-
"""First-class editor for OpenFOAM v13 topology-related dynamic mesh tools."""

import logging

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFormLayout, QGridLayout, QGroupBox, QLabel,
    QLineEdit, QPlainTextEdit, QWidget,
)

from foamflow.base.dynamic_mesh.distributor import DistributorType
from foamflow.base.dynamic_mesh.mesh_sequence import (
    MeshSequenceEvent, MeshSequenceLabelFormat, MeshSequenceSourceKind,
)
from foamflow.base.dynamic_mesh.refiner import RefinerTopoChanger
from foamflow.base.dynamic_mesh.topo_changer import TopoChangerType
from foamflow.base.dynamic_mesh.zones_generator import GeneratedZone, ZoneShape, ZoneType

logger = logging.getLogger(__name__)


def _set_combo_data(combo, value):
    index = combo.findData(value)
    combo.setCurrentIndex(max(0, index))


def _split_tokens(text):
    return [token.strip() for token in text.replace(",", " ").split() if token.strip()]


def _parse_libs(text):
    """Parse a free-form libs entry — ``("a.so" "b.so")``, ``a.so b.so`` or a
    bare name — into double-quoted library tokens for OpenFOAM list emission."""
    inner = (text or "").strip()
    if inner.startswith("(") and inner.endswith(")"):
        inner = inner[1:-1]
    return ['"%s"' % t for t in
            (tok.strip().strip('"').strip("'") for tok in inner.split()) if t]


def topology_compatibility_messages(topo_type, distributor_enabled, distributor_type,
                                    mesh_sequence_enabled=False,
                                    refiner_cell_zone="", zone_names=None):
    """Catalog-driven compatibility / cross-link / parallel-only notes for the
    current topoChanger + meshSequence + zones + distributor selection.

    Returns a list of human-readable strings (empty when everything is
    consistent). Pure function so it can be unit-tested without a Qt event loop.
    """
    from foamflow.openfoam.dynamic_mesh_capabilities import DynamicMeshCapabilityCatalog

    selected = []
    if topo_type == TopoChangerType.MESH_TO_MESH:
        selected.append("meshToMesh")
    elif topo_type == TopoChangerType.REFINER:
        selected.append("refiner")

    if distributor_enabled:
        selected.append(distributor_type.value
                        if isinstance(distributor_type, DistributorType)
                        else str(distributor_type))

    messages = []
    try:
        messages.extend(DynamicMeshCapabilityCatalog.load().check_compatibility(selected))
    except Exception:
        logger.debug('Dynamic-mesh capability catalogue unavailable',
                     exc_info=True)

    # meshToMesh rebuilds the whole mesh, so a redistribution step on top of it
    # is unsupported (cf. preflight COMPOSITION_BLOCKED). Stated explicitly so the
    # warning shows even if the catalog YAML omits the incompatible pair.
    if topo_type == TopoChangerType.MESH_TO_MESH and distributor_enabled:
        msg = "meshToMesh topoChanger cannot be combined with a distributor."
        if msg not in messages:
            messages.append(msg)

    # Cross-link: a mesh sequence is only consumed by a meshToMesh topoChanger.
    if mesh_sequence_enabled and topo_type != TopoChangerType.MESH_TO_MESH:
        messages.append(
            "Mesh sequence events are only consumed by a meshToMesh topoChanger; "
            "set topoChanger Type to meshToMesh.")

    # Cross-link: a refiner's cellZone must be produced by zonesGenerator.
    if topo_type == TopoChangerType.REFINER:
        zone = (refiner_cell_zone or "").strip()
        if zone and zone not in set(zone_names or []):
            messages.append(
                f"Refiner cell zone '{zone}' is not produced by any generated zone; "
                f"add it under Generated Zones.")

    if distributor_enabled:
        messages.append(
            "Distributor / load balancer only act in parallel (decomposed) runs; "
            "they have no effect in serial.")

    return messages


class TopologyToolsPanel(QGroupBox):
    """Guided UI for topoChanger, meshSequence, zonesGenerator, and distributor."""

    def __init__(self, parent=None):
        super().__init__("Topology Tools", parent)

        form = QFormLayout(self)
        self._form = form
        form.setHorizontalSpacing(10)
        form.setVerticalSpacing(6)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)

        guidance = QLabel(
            "Optional topology workflows. Only settings used by the selected "
            "workflow are shown.", self)
        guidance.setObjectName("topologyToolsGuidance")
        guidance.setWordWrap(True)
        form.addRow(guidance)

        self._topoType = QComboBox(self)
        self._topoType.setObjectName('topoType')
        self._topoType.addItem("None", TopoChangerType.NONE)
        self._topoType.addItem("meshToMesh", TopoChangerType.MESH_TO_MESH)
        self._topoType.addItem("refiner", TopoChangerType.REFINER)
        self._meshToMeshTimes = QLineEdit(self)
        self._meshToMeshTimes.setObjectName('meshToMeshTimes')
        self._meshToMeshTimes.setPlaceholderText("0.001 0.002 0.003")
        self._topoRepeat = QLineEdit(self)
        self._topoRepeat.setObjectName('topoRepeat')
        self._topoCycle = QLineEdit(self)
        self._topoCycle.setObjectName('topoCycle')
        self._topoBegin = QLineEdit(self)
        self._topoBegin.setObjectName('topoBegin')
        self._topoTimeDelta = QLineEdit(self)
        self._topoTimeDelta.setObjectName('topoTimeDelta')
        self._topoTimeDelta.setPlaceholderText("1e-6")

        self._refinerField = QLineEdit(self)
        self._refinerField.setObjectName('refinerField')
        self._refinerCellZone = QLineEdit(self)
        self._refinerCellZone.setObjectName('refinerCellZone')
        self._refinerMaxCells = QLineEdit(self)
        self._refinerMaxCells.setObjectName('refinerMaxCells')
        self._refinerMaxRefinement = QLineEdit(self)
        self._refinerMaxRefinement.setObjectName('refinerMaxRefinement')
        # v13 refiner::readDict() looks refineInterval / nBufferLayers /
        # dumpLevel up with no default, and the refinement band comes from
        # lower/upperRefineLevel — all of them belong on this form, not at a
        # hard-coded default the user cannot see.
        self._refinerInterval = QLineEdit(self)
        self._refinerInterval.setObjectName('refinerInterval')
        self._refinerInterval.setPlaceholderText("1")
        self._refinerLowerLevel = QLineEdit(self)
        self._refinerLowerLevel.setObjectName('refinerLowerLevel')
        self._refinerLowerLevel.setPlaceholderText("0.001")
        self._refinerUpperLevel = QLineEdit(self)
        self._refinerUpperLevel.setObjectName('refinerUpperLevel')
        self._refinerUpperLevel.setPlaceholderText("0.999")
        self._refinerBufferLayers = QLineEdit(self)
        self._refinerBufferLayers.setObjectName('refinerBufferLayers')
        self._refinerBufferLayers.setPlaceholderText("1")
        self._refinerDumpLevel = QCheckBox(self)
        self._refinerDumpLevel.setObjectName('refinerDumpLevel')
        self._refinerCorrectFluxes = QLineEdit(self)
        self._refinerCorrectFluxes.setObjectName('refinerCorrectFluxes')
        self._refinerCorrectFluxes.setPlaceholderText("phi none, rhoPhi none")

        form.addRow("topoChanger Type", self._topoType)
        form.addRow("meshToMesh Times", self._meshToMeshTimes)
        form.addRow("Repeat", self._topoRepeat)
        form.addRow("Cycle", self._topoCycle)
        form.addRow("Begin", self._topoBegin)
        form.addRow("Time Delta", self._topoTimeDelta)
        form.addRow("Refiner Field", self._refinerField)
        form.addRow("Refiner Cell Zone", self._refinerCellZone)
        form.addRow("Refiner Interval", self._refinerInterval)
        form.addRow("Refiner Lower Level", self._refinerLowerLevel)
        form.addRow("Refiner Upper Level", self._refinerUpperLevel)
        form.addRow("Refiner Buffer Layers", self._refinerBufferLayers)
        form.addRow("Refiner Max Cells", self._refinerMaxCells)
        form.addRow("Refiner Max Level", self._refinerMaxRefinement)
        form.addRow("Refiner Dump Level", self._refinerDumpLevel)
        form.addRow("Refiner Correct Fluxes", self._refinerCorrectFluxes)

        self._meshSequenceEnabled = QCheckBox(self)
        self._meshSequenceEnabled.setObjectName('meshSequenceEnabled')
        self._meshSequenceSource = QComboBox(self)
        self._meshSequenceSource.setObjectName('meshSequenceSource')
        self._meshSequenceSource.addItem("Imported", MeshSequenceSourceKind.IMPORTED)
        self._meshSequenceSource.addItem("Generated", MeshSequenceSourceKind.GENERATED)
        self._meshSequenceLabelFormat = QComboBox(self)
        self._meshSequenceLabelFormat.setObjectName('meshSequenceLabelFormat')
        self._meshSequenceLabelFormat.addItem("Time", MeshSequenceLabelFormat.TIME)
        self._meshSequenceLabelFormat.addItem("Crank Angle", MeshSequenceLabelFormat.CRANK_ANGLE)
        self._meshSequenceTargetRoot = QLineEdit(self)
        self._meshSequenceTargetRoot.setObjectName('meshSequenceTargetRoot')
        self._meshTimesTarget = QLineEdit(self)
        self._meshTimesTarget.setObjectName('meshTimesTarget')
        self._meshSequenceTimes = QPlainTextEdit(self)
        self._configureTextArea(self._meshSequenceTimes, minimum=72, maximum=112)
        self._meshSequenceTimes.setPlaceholderText("One mesh time per line")

        sequenceOptions = QWidget(self)
        sequenceLayout = QGridLayout(sequenceOptions)
        sequenceLayout.setContentsMargins(0, 0, 0, 0)
        sequenceLayout.setHorizontalSpacing(8)
        sequenceLayout.setVerticalSpacing(4)
        sequenceLayout.addWidget(QLabel("Source", sequenceOptions), 0, 0)
        sequenceLayout.addWidget(self._meshSequenceSource, 0, 1)
        sequenceLayout.addWidget(QLabel("Labels", sequenceOptions), 1, 0)
        sequenceLayout.addWidget(self._meshSequenceLabelFormat, 1, 1)
        sequenceLayout.setColumnStretch(1, 1)
        self._sequenceOptions = sequenceOptions

        form.addRow("Mesh Sequence", self._meshSequenceEnabled)
        form.addRow("Sequence Options", sequenceOptions)
        form.addRow("Sequence Target Root", self._meshSequenceTargetRoot)
        form.addRow("meshTimes Target", self._meshTimesTarget)
        form.addRow("Sequence Times", self._meshSequenceTimes)

        self._zonesText = QPlainTextEdit(self)
        self._configureTextArea(self._zonesText, minimum=80, maximum=128)
        self._zonesText.setPlaceholderText("name shape zoneType radius\nrefineZone cylinder cell 0.1")
        form.addRow("Generated Zones", self._zonesText)
        # Where the definitions are written. v13 reads constant/zonesGenerator
        # while building the mesh; the standalone createZones utility reads
        # system/createZonesDict. Same content, different consumer, so it is the
        # user's choice rather than a hard-coded destination.
        self._zonesTarget = QComboBox(self)
        self._zonesTarget.setObjectName("zonesTarget")
        self._zonesTarget.addItem("constant/zonesGenerator (during mesh construction)",
                                  "zonesGenerator")
        self._zonesTarget.addItem("system/createZonesDict (createZones utility)",
                                  "createZonesDict")
        form.addRow("Zone Definitions In", self._zonesTarget)

        self._distributorEnabled = QCheckBox(self)
        self._distributorEnabled.setObjectName('distributorEnabled')
        self._distributorType = QComboBox(self)
        self._distributorType.setObjectName('distributorType')
        self._distributorType.addItem("distributor", DistributorType.DISTRIBUTOR)
        self._distributorType.addItem("loadBalancer", DistributorType.LOAD_BALANCER)
        self._redistributionInterval = QLineEdit(self)
        self._redistributionInterval.setObjectName('redistributionInterval')
        self._maxImbalance = QLineEdit(self)
        self._maxImbalance.setObjectName('maxImbalance')
        self._multiConstraint = QCheckBox(self)
        self._multiConstraint.setObjectName('multiConstraint')
        # The runtime library carrying the distributor. Was hardcoded to
        # "fvMeshDistributors", which is not the name OpenFOAM loads — every
        # v13 tutorial writes ("libfvMeshDistributors.so").
        self._distributorLibs = QLineEdit(self)
        self._distributorLibs.setObjectName('distributorLibs')
        self._distributorLibs.setPlaceholderText('("libfvMeshDistributors.so")')

        form.addRow("Distributor", self._distributorEnabled)
        form.addRow("Distributor Type", self._distributorType)
        form.addRow("Redistribution Interval", self._redistributionInterval)
        form.addRow("Max Imbalance", self._maxImbalance)
        form.addRow("Multi-Constraint", self._multiConstraint)
        form.addRow("Distributor Libs", self._distributorLibs)

        self._compatibilityLabel = QLabel(self)
        self._compatibilityLabel.setWordWrap(True)
        self._compatibilityLabel.setStyleSheet("color: #b8860b;")  # dark goldenrod — advisory
        self._compatibilityLabel.setVisible(False)
        form.addRow(self._compatibilityLabel)

        self._topoType.currentIndexChanged.connect(self._updateEnabledState)
        self._distributorType.currentIndexChanged.connect(self._updateEnabledState)
        self._distributorEnabled.stateChanged.connect(self._updateEnabledState)
        # Cross-link inputs: recompute advisories when these change too.
        self._meshSequenceEnabled.stateChanged.connect(self._updateEnabledState)
        self._refinerCellZone.textChanged.connect(self._updateEnabledState)
        self._zonesText.textChanged.connect(self._updateEnabledState)
        self._updateEnabledState()

    @staticmethod
    def _configureTextArea(editor, minimum, maximum):
        editor.setMinimumHeight(minimum)
        editor.setMaximumHeight(maximum)
        editor.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        editor.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

    def _setRowVisible(self, field, visible):
        label = self._form.labelForField(field)
        if label is not None:
            label.setVisible(visible)
        field.setVisible(visible)

    def _generatedZoneNames(self):
        return [parts[0] for parts in
                (line.split() for line in self._zonesText.toPlainText().splitlines())
                if parts]

    def load(self, dynamicMesh):
        topo = dynamicMesh.topoChanger
        _set_combo_data(self._topoType, topo.changerType)
        self._meshToMeshTimes.setText(" ".join(str(t) for t in topo.timesInline))
        self._topoRepeat.setText(str(topo.repeat))
        self._topoCycle.setText(str(topo.cycle))
        self._topoBegin.setText(str(topo.begin))
        self._topoTimeDelta.setText(str(topo.timeDelta or "1e-6"))

        refiner = topo.refiner if isinstance(topo.refiner, RefinerTopoChanger) else RefinerTopoChanger()
        self._refinerField.setText(str(refiner.field))
        self._refinerCellZone.setText(str(refiner.cellZone))
        self._refinerMaxCells.setText(str(refiner.maxCells))
        self._refinerMaxRefinement.setText(str(refiner.maxRefinement))
        self._refinerInterval.setText(str(refiner.refineInterval))
        self._refinerLowerLevel.setText(str(refiner.lowerRefineLevel))
        self._refinerUpperLevel.setText(str(refiner.upperRefineLevel))
        self._refinerBufferLayers.setText(str(refiner.nBufferLayers))
        self._refinerDumpLevel.setChecked(bool(int(refiner.dumpLevel or 0)))
        self._refinerCorrectFluxes.setText(
            ", ".join(f"{name} {method}" for name, method in refiner.correctFluxes))

        sequence = dynamicMesh.meshSequence
        self._meshSequenceEnabled.setChecked(sequence.enabled)
        _set_combo_data(self._meshSequenceSource, sequence.sourceKind)
        _set_combo_data(self._meshSequenceLabelFormat, sequence.labelFormat)
        self._meshSequenceTargetRoot.setText(sequence.targetRoot)
        self._meshTimesTarget.setText(sequence.meshTimesTarget)
        self._meshSequenceTimes.setPlainText(
            "\n".join(event.effectiveTimeName for event in sequence.events))

        zoneLines = []
        for zone in dynamicMesh.zonesGenerator.zones:
            shape = zone.shape.value if isinstance(zone.shape, ZoneShape) else str(zone.shape)
            zoneType = zone.zoneType.value if isinstance(zone.zoneType, ZoneType) else str(zone.zoneType)
            zoneLines.append(f"{zone.name} {shape} {zoneType} {zone.radius}")
        self._zonesText.setPlainText("\n".join(zoneLines))

        adv = dynamicMesh.advancedOptions
        self._distributorEnabled.setChecked(adv.distributorEnabled)
        distType = adv.distributorType or "none"
        try:
            _set_combo_data(self._distributorType, DistributorType(distType))
        except ValueError:
            _set_combo_data(self._distributorType, DistributorType.DISTRIBUTOR)
        coeffs = dict(adv.distributorCoeffs or {})
        self._redistributionInterval.setText(str(coeffs.get("redistributionInterval", 10)))
        self._maxImbalance.setText(str(coeffs.get("maxImbalance", 0.1)))
        self._multiConstraint.setChecked(str(coeffs.get("multiConstraint", "false")).lower() == "true")
        libs = coeffs.get("libs", "")
        if isinstance(libs, (list, tuple)):
            libs = " ".join(str(x) for x in libs)
        self._distributorLibs.setText(str(libs))
        self._updateEnabledState()

    def apply(self, dynamicMesh):
        topo = dynamicMesh.topoChanger
        topoType = self._topoType.currentData() or TopoChangerType.NONE
        topo.changerType = topoType
        topo.timesInline = _split_tokens(self._meshToMeshTimes.text())
        topo.repeat = self._topoRepeat.text().strip()
        topo.cycle = self._topoCycle.text().strip()
        topo.begin = self._topoBegin.text().strip()
        topo.timeDelta = self._topoTimeDelta.text().strip() or "1e-6"
        if topoType == TopoChangerType.REFINER:
            refiner = topo.refiner if isinstance(topo.refiner, RefinerTopoChanger) else RefinerTopoChanger()
            refiner.field = self._refinerField.text().strip() or "alpha.water"
            refiner.cellZone = self._refinerCellZone.text().strip()
            refiner.maxCells = int(float(self._refinerMaxCells.text().strip() or 200000))
            refiner.maxRefinement = int(float(self._refinerMaxRefinement.text().strip() or 2))
            refiner.refineInterval = int(float(self._refinerInterval.text().strip() or 1))
            refiner.lowerRefineLevel = float(self._refinerLowerLevel.text().strip() or 0.001)
            refiner.upperRefineLevel = float(self._refinerUpperLevel.text().strip() or 0.999)
            refiner.nBufferLayers = int(float(self._refinerBufferLayers.text().strip() or 1))
            refiner.dumpLevel = 1 if self._refinerDumpLevel.isChecked() else 0
            # "phi none, rhoPhi none" -> [('phi','none'), ('rhoPhi','none')]
            fluxes = []
            for entry in self._refinerCorrectFluxes.text().split(","):
                parts = entry.split()
                if len(parts) == 2:
                    fluxes.append((parts[0], parts[1]))
                elif len(parts) == 1:
                    fluxes.append((parts[0], "none"))
            refiner.correctFluxes = fluxes
            topo.refiner = refiner
        elif topoType != TopoChangerType.REFINER:
            topo.refiner = None

        sequence = dynamicMesh.meshSequence
        sequence.enabled = self._meshSequenceEnabled.isChecked()
        sequence.sourceKind = self._meshSequenceSource.currentData() or MeshSequenceSourceKind.IMPORTED
        sequence.labelFormat = self._meshSequenceLabelFormat.currentData() or MeshSequenceLabelFormat.TIME
        sequence.targetRoot = self._meshSequenceTargetRoot.text().strip()
        sequence.meshTimesTarget = self._meshTimesTarget.text().strip()
        sequence.repeat = topo.repeat
        sequence.timeDelta = topo.timeDelta
        existing = {event.effectiveTimeName: event for event in sequence.events if event.effectiveTimeName}
        events = []
        for label in self._meshSequenceTimes.toPlainText().splitlines():
            label = label.strip()
            if not label:
                continue
            event = existing.get(label) or MeshSequenceEvent(userTime=label, timeName=label)
            event.userTime = event.userTime or label
            event.timeName = event.timeName or label
            events.append(event)
        sequence.events = events

        existingZones = {zone.name: zone for zone in dynamicMesh.zonesGenerator.zones if zone.name}
        zones = []
        for line in self._zonesText.toPlainText().splitlines():
            parts = line.split()
            if not parts:
                continue
            name = parts[0]
            zone = existingZones.get(name) or GeneratedZone(name=name)
            if len(parts) > 1:
                try:
                    zone.shape = ZoneShape(parts[1])
                except ValueError:
                    pass
            if len(parts) > 2:
                try:
                    zone.zoneType = ZoneType(parts[2])
                except ValueError:
                    pass
            if len(parts) > 3:
                zone.radius = parts[3]
            zones.append(zone)
        dynamicMesh.zonesGenerator.zones = zones
        dynamicMesh.zonesGenerator.target = (
            self._zonesTarget.currentData() or "zonesGenerator")

        adv = dynamicMesh.advancedOptions
        adv.topoChangerEnabled = False
        adv.topoChangerType = "none"
        adv.topoChangerCoeffs = {}

        distType = self._distributorType.currentData() or DistributorType.DISTRIBUTOR
        adv.distributorEnabled = self._distributorEnabled.isChecked()
        adv.distributorType = distType.value if adv.distributorEnabled else "none"
        if adv.distributorEnabled:
            coeffs = {
                "type": adv.distributorType,
                "redistributionInterval": int(float(self._redistributionInterval.text().strip() or 10)),
            }
            if distType == DistributorType.DISTRIBUTOR:
                coeffs["maxImbalance"] = float(self._maxImbalance.text().strip() or 0.1)
            elif self._multiConstraint.isChecked():
                coeffs["multiConstraint"] = "true"
            libs = _parse_libs(self._distributorLibs.text()) or ['"libfvMeshDistributors.so"']
            # A list, so FoamFileGenerator writes `libs ("lib.so");` — a plain
            # string comes out single-quoted and OpenFOAM cannot load it.
            coeffs["libs"] = libs
            adv.distributorCoeffs = coeffs
        else:
            adv.distributorCoeffs = {}

    def _updateEnabledState(self, *args):
        topoType = self._topoType.currentData() or TopoChangerType.NONE
        isMeshToMesh = topoType == TopoChangerType.MESH_TO_MESH
        isRefiner = topoType == TopoChangerType.REFINER
        for widget in (
            self._meshToMeshTimes, self._topoRepeat, self._topoCycle,
            self._topoBegin, self._topoTimeDelta,
        ):
            widget.setEnabled(isMeshToMesh)
            self._setRowVisible(widget, isMeshToMesh)
        for widget in (
            self._refinerField, self._refinerCellZone,
            self._refinerInterval, self._refinerLowerLevel, self._refinerUpperLevel,
            self._refinerBufferLayers, self._refinerMaxCells,
            self._refinerMaxRefinement, self._refinerDumpLevel,
            self._refinerCorrectFluxes,
        ):
            widget.setEnabled(isRefiner)
            self._setRowVisible(widget, isRefiner)

        sequenceEnabled = self._meshSequenceEnabled.isChecked()
        for widget in (
            self._sequenceOptions, self._meshSequenceTargetRoot,
            self._meshTimesTarget, self._meshSequenceTimes,
        ):
            widget.setEnabled(sequenceEnabled)
            self._setRowVisible(widget, sequenceEnabled)

        distributorEnabled = self._distributorEnabled.isChecked()
        distType = self._distributorType.currentData() or DistributorType.DISTRIBUTOR
        for widget in (self._distributorType, self._redistributionInterval,
                       self._distributorLibs):
            widget.setEnabled(distributorEnabled)
            self._setRowVisible(widget, distributorEnabled)
        self._maxImbalance.setEnabled(
            distributorEnabled and distType == DistributorType.DISTRIBUTOR)
        self._multiConstraint.setEnabled(
            distributorEnabled and distType == DistributorType.LOAD_BALANCER)
        self._setRowVisible(
            self._maxImbalance,
            distributorEnabled and distType == DistributorType.DISTRIBUTOR)
        self._setRowVisible(
            self._multiConstraint,
            distributorEnabled and distType == DistributorType.LOAD_BALANCER)

        messages = topology_compatibility_messages(
            topoType, distributorEnabled, distType,
            mesh_sequence_enabled=sequenceEnabled,
            refiner_cell_zone=self._refinerCellZone.text(),
            zone_names=self._generatedZoneNames())
        self._compatibilityLabel.setText("\n".join(f"⚠ {m}" for m in messages))
        self._compatibilityLabel.setVisible(bool(messages))
