# -*- coding: utf-8 -*-
"""First-class editor for OpenFOAM v13 topology-related dynamic mesh tools."""

import copy
import json
import logging

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFormLayout, QGridLayout, QGroupBox, QLabel,
    QLineEdit, QPlainTextEdit, QWidget,
)

from foamflow.base.dynamic_mesh.dict_utils import load_dict_text
from foamflow.view.setup.fit_label import FitLabel
from foamflow.view.widgets.layout_sizing import FORM_ROW_SPACING, GROUP_MARGIN
from foamflow.view.setup.themed_style import themedStyle
from foamflow.view.theming import status_colors
from foamflow.base.dynamic_mesh.distributor import DistributorType
from foamflow.base.dynamic_mesh.mesh_sequence import (
    MeshSequenceEvent, MeshSequenceLabelFormat, MeshSequenceSourceKind, MESH_LOCATION_TIP, mesh_location_text,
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
        form.setVerticalSpacing(FORM_ROW_SPACING)
        form.setContentsMargins(GROUP_MARGIN, GROUP_MARGIN, GROUP_MARGIN, GROUP_MARGIN)  # UI-F-018
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)

        guidance = FitLabel(
            "Optional topology workflows. Only settings used by the selected "
            "workflow are shown.", self)
        guidance.setObjectName("topologyToolsGuidance")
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
        # fvMeshTopoChanger / fvMeshMover / fvMeshDistributor optional `velocityFields` (SMC-044)
        self._topoVelocityFields = QLineEdit(self)
        self._topoVelocityFields.setObjectName('topoVelocityFields')
        self._moverVelocityFields = QLineEdit(self)
        self._moverVelocityFields.setObjectName('moverVelocityFields')
        self._distributorVelocityFields = QLineEdit(self)
        self._distributorVelocityFields.setObjectName('distributorVelocityFields')
        self._refinerVelocityFields = QLineEdit(self)
        self._refinerVelocityFields.setObjectName('refinerVelocityFields')
        self._refinerRegions = QPlainTextEdit(self)
        self._refinerRegions.setObjectName('refinerRegions')
        self._refinerRegions.setFixedHeight(70)
        self._refinerRegions.setPlaceholderText('refinementRegions as YAML/JSON (optional)')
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
        form.addRow("Topo Changer Velocity Fields", self._topoVelocityFields)
        form.addRow("Refiner Field", self._refinerField)
        form.addRow("Refiner Cell Zone", self._refinerCellZone)
        form.addRow("Refiner Interval", self._refinerInterval)
        form.addRow("Refiner Lower Level", self._refinerLowerLevel)
        form.addRow("Refiner Upper Level", self._refinerUpperLevel)
        form.addRow("Refiner Buffer Layers", self._refinerBufferLayers)
        form.addRow("Refiner Max Cells", self._refinerMaxCells)
        form.addRow("Refiner Max Level", self._refinerMaxRefinement)
        form.addRow("Refiner Dump Level", self._refinerDumpLevel)
        form.addRow("Refiner Velocity Fields", self._refinerVelocityFields)
        form.addRow("Refiner Regions", self._refinerRegions)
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
        # owner 2026-12-17: no typed root; v13 reads constant/meshes/<time>[/<region>]/polyMesh only
        self._meshSequenceLocation = QLabel(mesh_location_text(''), self)
        self._meshSequenceLocation.setObjectName('meshSequenceLocation')
        self._meshSequenceLocation.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self._meshSequenceLocation.setToolTip(MESH_LOCATION_TIP)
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
        form.addRow("Mesh Location", self._meshSequenceLocation)
        form.addRow("meshTimes Target", self._meshTimesTarget)
        form.addRow("Sequence Times", self._meshSequenceTimes)

        self._zonesText = QPlainTextEdit(self)
        self._configureTextArea(self._zonesText, minimum=80, maximum=128)
        self._zonesText.setPlaceholderText("name shape zoneType radius [x1 y1 z1 x2 y2 z2] [moveUpdate]\nignition cylinder cell 0.0015 0 0 0.09 0 0 0.1 moveUpdate")
        self._zonesText.setToolTip(ZONE_LINE_HELP)  # step E: the key=value words of the other zone generators
        form.addRow("Generated Zones", self._zonesText)
        # Where the definitions are written. v13 reads constant/zonesGenerator
        # while building the mesh; the standalone createZones utility reads
        # system/createZonesDict. Same content, different consumer, so it is the
        # user's choice rather than a hard-coded destination.
        self._zonesTarget = QComboBox(self)
        self._zonesTarget.setObjectName("zonesTarget"); self._zonesTarget.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon); self._zonesTarget.setMinimumContentsLength(16)  # its 50-char items set the page's minimum width (686 > 460 offscreen); kept on one line: lines below are register-cited
        self._zonesTarget.addItem("zonesGenerator (mesh construction)",
                                  "zonesGenerator")
        self._zonesTarget.setItemData(0, "constant/zonesGenerator (during mesh construction)",
                                      Qt.ItemDataRole.ToolTipRole)
        self._zonesTarget.addItem("system/createZonesDict (createZones utility)",
                                  "createZonesDict")
        self._zonesTarget.setToolTip("Where the zone definitions are written. The opened list shows "
                                     "every item in full.")
        # the closed combo elides to the room there is; the opened list keeps its full width
        self._zonesTarget.view().setMinimumWidth(
            max(341, self._zonesTarget.view().sizeHintForColumn(0) + 24))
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
        # FA-A06-9: these are integers in OpenFOAM; a decimal must not be typed and silently cut
        from PySide6.QtGui import QIntValidator
        for _edit in (self._refinerMaxCells, self._refinerMaxRefinement, self._refinerInterval,
                      self._refinerBufferLayers, self._redistributionInterval):
            _edit.setValidator(QIntValidator(0, 2147483647, _edit))
        form.addRow("Max Imbalance", self._maxImbalance)
        form.addRow("Multi-Constraint", self._multiConstraint)
        form.addRow("Distributor Libs", self._distributorLibs)
        form.addRow("Distributor Velocity Fields", self._distributorVelocityFields)
        form.addRow("Mover Velocity Fields", self._moverVelocityFields)

        self._compatibilityLabel = FitLabel("", self)
        themedStyle(self._compatibilityLabel, lambda: f"color: {status_colors.warning()};")  # advisory
        self._compatibilityLabel.setVisible(False)
        form.addRow(self._compatibilityLabel)

        self._topoType.currentIndexChanged.connect(self._updateEnabledState)
        self._distributorType.currentIndexChanged.connect(self._updateEnabledState)
        self._distributorEnabled.stateChanged.connect(self._updateEnabledState)
        # Cross-link inputs: recompute advisories when these change too.
        self._meshSequenceEnabled.stateChanged.connect(self._updateEnabledState)
        self._refinerCellZone.textChanged.connect(self._updateEnabledState)
        self._topoRepeat.textChanged.connect(self._updateEnabledState)  # AUD-137
        self._topoCycle.textChanged.connect(self._updateEnabledState)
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
        self._topoVelocityFields.setText(" ".join(topo.velocityFields))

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
        self._refinerVelocityFields.setText(" ".join(refiner.velocityFields))
        self._refinerRegions.setPlainText(
            json.dumps(refiner.refinementRegions, indent=1) if refiner.refinementRegions else "")
        self._refinerCorrectFluxes.setText(
            ", ".join(f"{name} {method}" for name, method in refiner.correctFluxes))

        sequence = dynamicMesh.meshSequence
        self._meshSequenceEnabled.setChecked(sequence.enabled)
        _set_combo_data(self._meshSequenceSource, sequence.sourceKind)
        _set_combo_data(self._meshSequenceLabelFormat, sequence.labelFormat)
        self._meshSequenceLocation.setText(
            mesh_location_text(sequence.effective_region(getattr(dynamicMesh, 'region', '') or '')))
        self._meshTimesTarget.setText(sequence.meshTimesTarget)
        self._meshSequenceTimes.setPlainText(
            "\n".join(event.effectiveTimeName for event in sequence.events))

        zoneLines = []
        for zone in dynamicMesh.zonesGenerator.zones:
            shape = zone.shape.value if isinstance(zone.shape, ZoneShape) else str(zone.shape)
            zoneType = zone.zoneType.value if isinstance(zone.zoneType, ZoneType) else str(zone.zoneType)
            zoneLines.append(formatZoneLine(zone))  # GG-178/258: + point1 point2 [moveUpdate]
        self._zonesText.setPlainText("\n".join(zoneLines))
        # FA-A06-1: the stored target comes back; the next save no longer moves the zones
        _set_combo_data(self._zonesTarget, getattr(dynamicMesh.zonesGenerator, 'target', None) or "zonesGenerator")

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
        # AUD-123: loadBalancer_fvMeshDistributor.C:58 defaults multiConstraint to true
        self._multiConstraint.setChecked(str(coeffs.get("multiConstraint", "true")).lower() == "true")
        libs = coeffs.get("libs", "")
        if isinstance(libs, (list, tuple)):
            libs = " ".join(str(x) for x in libs)
        self._distributorLibs.setText(str(libs))
        self._distributorVelocityFields.setText(" ".join(coeffs.get("velocityFields", []) or []))
        self._moverVelocityFields.setText(" ".join(adv.moverVelocityFields))
        # Only meaningful (and only shown) once a mover is configured.
        from foamflow.base.dynamic_mesh.dynamic_mesh import MoverType, resolveMoverType
        self._setRowVisible(self._moverVelocityFields,
                            resolveMoverType(dynamicMesh) != MoverType.NONE or bool(adv.moverVelocityFields))
        self._updateEnabledState()

    def validate(self, dynamicMesh):
        """AUD-136/137/110: ValueError (a sentence for the user) for text apply() could not turn into the
        model; nothing of the model is touched before this passes."""
        topoType = self._topoType.currentData() or TopoChangerType.NONE

        def number(edit, label):
            text = edit.text().strip()
            if text:
                try:
                    float(text)
                except (ValueError, OverflowError):
                    raise ValueError(f'{label} must be a number (got "{text}").') from None

        if topoType == TopoChangerType.REFINER:
            for edit, label in ((self._refinerMaxCells, 'Refiner Max Cells'),
                                (self._refinerMaxRefinement, 'Refiner Max Refinement'),
                                (self._refinerInterval, 'Refiner Interval'),
                                (self._refinerLowerLevel, 'Refiner Lower Level'),
                                (self._refinerUpperLevel, 'Refiner Upper Level'),
                                (self._refinerBufferLayers, 'Refiner Buffer Layers')):
                number(edit, label)
            if not self._refinerField.text().strip():
                raise ValueError('Refiner Field is required: name the phase fraction field that '
                                 'drives refinement (alpha.<phase>).')
            try:  # AUD-136
                _requireMapping(self._refinerRegions.toPlainText(), load_dict_text)  # FA-A06-6
            except Exception:
                raise ValueError('Refiner Regions is not valid JSON or YAML.') from None
        if self._distributorEnabled.isChecked():
            number(self._redistributionInterval, 'Redistribution Interval')
            # FA-A78-2: distributor_fvMeshDistributor.C:90,115 and loadBalancer_fvMeshDistributor.C:98
            # take timeIndex % redistributionInterval (a label): 0 is an integer division by zero.
            text = self._redistributionInterval.text().strip()
            if text and not (float(text).is_integer() and float(text) >= 1):
                raise ValueError(f'Redistribution Interval must be a whole number of 1 or more (got "{text}").')
            if (self._distributorType.currentData() or DistributorType.DISTRIBUTOR) in (DistributorType.DISTRIBUTOR, DistributorType.LOAD_BALANCER):  # FA-A06-7
                number(self._maxImbalance, 'Max Imbalance')
        if topoType == TopoChangerType.MESH_TO_MESH: [number(e, l) for e, l in ((self._topoRepeat, 'Repeat'), (self._topoCycle, 'Cycle'), (self._topoBegin, 'Begin'))]  # FA-A06-8 meshToMesh_fvMeshTopoChanger.C:122,127
        if (topoType == TopoChangerType.MESH_TO_MESH
                and self._topoRepeat.text().strip() and self._topoCycle.text().strip()):
            # meshToMesh_fvMeshTopoChanger.C:134-139
            raise ValueError('Repeat and Cycle cannot both be set: v13 stops with "Both repeat and cycle '
                             'options specified". Clear one of them.')
        existing = {zone.name: copy.deepcopy(zone) for zone in dynamicMesh.zonesGenerator.zones if zone.name}
        for line in self._zonesText.toPlainText().splitlines():
            parseZoneLine(line, existing)

    def apply(self, dynamicMesh):
        self.validate(dynamicMesh)
        topo = dynamicMesh.topoChanger
        topoType = self._topoType.currentData() or TopoChangerType.NONE
        topo.changerType = topoType
        topo.timesInline = _split_tokens(self._meshToMeshTimes.text())
        topo.repeat = self._topoRepeat.text().strip()
        topo.cycle = self._topoCycle.text().strip()
        topo.begin = self._topoBegin.text().strip()
        topo.timeDelta = self._topoTimeDelta.text().strip() or "1e-6"
        topo.velocityFields = (self._topoVelocityFields.text().split()
                               if topoType == TopoChangerType.MESH_TO_MESH else [])
        if topoType == TopoChangerType.REFINER:
            refiner = topo.refiner if isinstance(topo.refiner, RefinerTopoChanger) else RefinerTopoChanger()
            refiner.field = self._refinerField.text().strip()
            refiner.cellZone = self._refinerCellZone.text().strip()
            refiner.maxCells = int(float(self._refinerMaxCells.text().strip() or 200000))
            refiner.maxRefinement = int(float(self._refinerMaxRefinement.text().strip() or 2))
            refiner.refineInterval = int(float(self._refinerInterval.text().strip() or 1))
            refiner.lowerRefineLevel = float(self._refinerLowerLevel.text().strip() or 0.001)
            refiner.upperRefineLevel = float(self._refinerUpperLevel.text().strip() or 0.999)
            refiner.nBufferLayers = int(float(self._refinerBufferLayers.text().strip() or 1))
            refiner.dumpLevel = 1 if self._refinerDumpLevel.isChecked() else 0
            refiner.velocityFields = self._refinerVelocityFields.text().split()
            refiner.refinementRegions = load_dict_text(self._refinerRegions.toPlainText())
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
            zone = parseZoneLine(line, existingZones)
            if zone is not None:
                zones.append(zone)
        dynamicMesh.zonesGenerator.zones = zones
        dynamicMesh.zonesGenerator.target = (
            self._zonesTarget.currentData() or "zonesGenerator")

        adv = dynamicMesh.advancedOptions
        adv.moverVelocityFields = self._moverVelocityFields.text().split()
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
            # FA-A06-7: loadBalancer derives from distributor and uses maxImbalance (loadBalancer_fvMeshDistributor.C:57,182)
            coeffs["maxImbalance"] = float(self._maxImbalance.text().strip() or 0.1)
            if distType == DistributorType.LOAD_BALANCER:  # AUD-123: written in both states (v13 reads true when it is absent)
                coeffs["multiConstraint"] = "true" if self._multiConstraint.isChecked() else "false"
            libs = _parse_libs(self._distributorLibs.text()) or ['"libfvMeshDistributors.so"']
            # A list, so FoamFileGenerator writes `libs ("lib.so");` — a plain
            # string comes out single-quoted and OpenFOAM cannot load it.
            coeffs["libs"] = libs
            if self._distributorVelocityFields.text().split():
                coeffs["velocityFields"] = self._distributorVelocityFields.text().split()
            adv.distributorCoeffs = coeffs
        else:
            adv.distributorCoeffs = {}

    def _updateEnabledState(self, *args):
        topoType = self._topoType.currentData() or TopoChangerType.NONE
        isMeshToMesh = topoType == TopoChangerType.MESH_TO_MESH
        isRefiner = topoType == TopoChangerType.REFINER
        for widget in (
            self._meshToMeshTimes, self._topoRepeat, self._topoCycle,
            self._topoBegin, self._topoTimeDelta, self._topoVelocityFields,
        ):
            widget.setEnabled(isMeshToMesh)
            self._setRowVisible(widget, isMeshToMesh)
        # AUD-137: v13 meshToMesh stops when both are given, so setting one disables the other
        # (both stay editable when a loaded project already has both, so one can be cleared).
        repeatSet, cycleSet = bool(self._topoRepeat.text().strip()), bool(self._topoCycle.text().strip())
        if isMeshToMesh:
            self._topoRepeat.setEnabled(not cycleSet or repeatSet)
            self._topoCycle.setEnabled(not repeatSet or cycleSet)
        for widget in (
            self._refinerField, self._refinerCellZone,
            self._refinerInterval, self._refinerLowerLevel, self._refinerUpperLevel,
            self._refinerBufferLayers, self._refinerMaxCells,
            self._refinerMaxRefinement, self._refinerDumpLevel,
            self._refinerCorrectFluxes, self._refinerVelocityFields, self._refinerRegions,
        ):
            widget.setEnabled(isRefiner)
            self._setRowVisible(widget, isRefiner)

        sequenceEnabled = self._meshSequenceEnabled.isChecked()
        for widget in (
            self._sequenceOptions, self._meshSequenceLocation,
            self._meshTimesTarget, self._meshSequenceTimes,
        ):
            widget.setEnabled(sequenceEnabled)
            self._setRowVisible(widget, sequenceEnabled)

        distributorEnabled = self._distributorEnabled.isChecked()
        distType = self._distributorType.currentData() or DistributorType.DISTRIBUTOR
        for widget in (self._distributorType, self._redistributionInterval,
                       self._distributorLibs, self._distributorVelocityFields):
            widget.setEnabled(distributorEnabled)
            self._setRowVisible(widget, distributorEnabled)
        self._maxImbalance.setEnabled(
            distributorEnabled)  # FA-A06-7: both distributor types read maxImbalance
        self._multiConstraint.setEnabled(
            distributorEnabled and distType == DistributorType.LOAD_BALANCER)
        self._setRowVisible(
            self._maxImbalance,
            distributorEnabled)  # FA-A06-7: both distributor types read maxImbalance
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


def _fmt_num(v):
    v = float(v)
    return str(int(v)) if v == int(v) else repr(v)


# Step E (GAP-V04-24..42, GAP-V07-40): the words a Generated Zones line takes for the further OpenFOAM 13
# zoneGenerators (src/meshTools/zoneGenerators), after name shape zoneType [radius x1 y1 z1 x2 y2 z2].
ZONE_LINE_HELP = (
    "One zone per line: name shape zoneType radius x1 y1 z1 x2 y2 z2 [words]\n"
    "annulus: radius = outer radius, radius2=<inner>; point 1 and point 2 on the axis\n"
    "hemisphere: point 1 = centre, point 2 = axis, radius\n"
    "box: box=x1,y1,z1,x2,y2,z2 adds a further box (boxes)\n"
    "patch: patches=a,b  (a face zone of the patch faces)\n"
    "face / point / union / intersection / difference / invert / remove: from=zoneA,zoneB  (zones above or in the mesh)\n"
    "flip / normal / orient / periodic: from=zone  (one zone)\n"
    "face: cellFaces=all|inner|outer|outerInternal    normal: point 2 = normal, tol=<cos tolerance>\n"
    "orient: point 2 = normal, or orientBy=outsidePoint with point 1 the outside point\n"
    "set: setName=<set> (default the zone name)    periodic: begin= end= repeat= deactivate=true\n"
    "clear (no words), write (zoneType)")

_LIST_WORDS = ('from', 'patches')


def _zoneWords(zone):
    """The step E key=value words of a zone (see ZONE_LINE_HELP)."""
    words = []
    if zone.sources:
        words.append('from=' + ','.join(zone.sources))
    if zone.patches:
        words.append('patches=' + ','.join(zone.patches))
    words += [f'{k}={v}' for k, v in zone.options.items()]
    words += ['box=' + ','.join(_fmt_num(x) for x in b) for b in zone.boxes]
    return words


def formatZoneLine(zone):
    """One Generated Zones text line:
    ``name shape zoneType radius x1 y1 z1 x2 y2 z2 [radius2=<r>] [moveUpdate]``
    (``radius`` is radius1 and ``radius2=`` is written for a truncatedCone only, AUD-110).

    GG-178/GG-258: point1/point2 (a sphere's centre is point1) and moveUpdate
    had no representation, so a typed zone was written with (0 0 0) points.
    """
    shape = zone.shape.value if isinstance(zone.shape, ZoneShape) else str(zone.shape)
    zoneType = 'face' if shape == 'plane' else zone.zoneType.value if isinstance(zone.zoneType, ZoneType) else str(zone.zoneType)  # FA-A73-14
    pts = ' '.join(_fmt_num(c) for c in zone.point1.toFloatList() + zone.point2.toFloatList())
    return (f"{zone.name} {shape} {zoneType} {zone.radius} {pts}"
            + (f" radius2={zone.radius2}" if shape in ('truncatedCone', 'annulus') else "")
            + (" moveUpdate" if zone.moveUpdate else "")
            + ''.join(' ' + w for w in _zoneWords(zone)))


def parseZoneLine(line, existingZones):
    """Parse a Generated Zones text line (see formatZoneLine); None for a blank
    line. The old four-token form ``name shape zoneType radius`` still parses.
    ValueError for a shape or zone type v13 does not have (AUD-110: it used to fall back to a cylinder)."""
    from foamflow.base.xml_helper import Vector
    from foamflow_core.pfloat import PFloat
    parts = line.split()
    if not parts:
        return None
    flags = [p for p in parts[1:] if p.lower() in ('moveupdate', 'moveupdate=true')]
    radius2 = [p for p in parts[1:] if p.lower().startswith('radius2=')]
    words = [p for p in parts[1:] if '=' in p and p not in flags and p not in radius2]  # step E key=value words
    parts = [parts[0]] + [p for p in parts[1:] if p not in flags and p not in radius2 and p not in words]
    name = parts[0]
    zone = existingZones.get(name) or GeneratedZone(name=name)
    if len(parts) > 1:
        try:
            zone.shape = ZoneShape(parts[1])
        except ValueError:
            raise ValueError(
                f'Generated zone "{name}": "{parts[1]}" is not a v13 zone shape '
                f'({", ".join(m.value for m in ZoneShape)}).') from None
    if len(parts) > 2:
        try:
            zone.zoneType = ZoneType(parts[2])
        except ValueError:
            raise ValueError(
                f'Generated zone "{name}": "{parts[2]}" is not a zone type '
                f'({", ".join(m.value for m in ZoneType)}).') from None
    if zone.shape is ZoneShape.PLANE:   # FA-A73-14: v13 plane always makes a faceZone (plane_zoneGenerator.C:67-69)
        if len(parts) > 2 and zone.zoneType is not ZoneType.FACE:
            raise ValueError(f'Generated zone "{name}": a plane makes a face zone; use zone type "face".')
        zone.zoneType = ZoneType.FACE
    if radius2:
        zone.radius2 = radius2[0].split('=', 1)[1]
    if len(parts) > 3:
        zone.radius = parts[3]
    if len(parts) >= 10:
        c = parts[4:10]
        zone.point1 = Vector(PFloat(c[0]), PFloat(c[1]), PFloat(c[2]))
        zone.point2 = Vector(PFloat(c[3]), PFloat(c[4]), PFloat(c[5]))
    zone.moveUpdate = bool(flags)
    _applyZoneWords(zone, words)
    return zone


def _requireMapping(text, load):
    """FA-A06-6: non-empty Refiner Regions text must parse to a mapping; anything else (OpenFOAM
    dictionary syntax, a bare word, a list) was stored as {} and the regions were dropped."""
    import json
    import yaml
    load(text)
    if text and text.strip():
        try:
            data = json.loads(text)
        except Exception:
            data = yaml.safe_load(text)
        if not isinstance(data, dict):
            raise ValueError('not a mapping')


def _applyZoneWords(zone, words, check=True):
    """Step E: the key=value words (ZONE_LINE_HELP) into the zone; ValueError for what OpenFOAM 13 would refuse."""
    zone.sources, zone.patches, zone.options, zone.boxes = [], [], {}, []
    for word in words:
        key, value = word.split('=', 1)
        if key in _LIST_WORDS:
            names = [n for n in value.split(',') if n]
            if key == 'from':
                zone.sources = names
            else:
                zone.patches = names
        elif key == 'box':
            try:
                box = [float(x) for x in value.split(',')]
            except ValueError:
                box = []
            if len(box) != 6:
                raise ValueError(f'Generated zone "{zone.name}": box= needs six numbers x1,y1,z1,x2,y2,z2.')
            zone.boxes.append(box)
        else:
            zone.options[key] = value
    errors = [] if not check else zone._stepEErrors(zone.shape.value if hasattr(zone.shape, 'value') else str(zone.shape))
    if errors:
        raise ValueError(errors[0])


# ---------------------------------------------------------------------------
# S5-2: the panel hands its values to the command rules
# (foamflow/commands/dynamic_mesh/topology_rules.py, command dynamic_mesh.topology.set);
# the methods above stay as written and are kept as ``__wrapped__``.
from foamflow.commands.dynamic_mesh import topology_rules  # noqa: E402

_VALUE_WIDGETS = {
    'topo_type': '_topoType', 'mesh_to_mesh_times': '_meshToMeshTimes', 'repeat': '_topoRepeat',
    'cycle': '_topoCycle', 'begin': '_topoBegin', 'time_delta': '_topoTimeDelta',
    'topo_velocity_fields': '_topoVelocityFields', 'refiner_field': '_refinerField',
    'refiner_cell_zone': '_refinerCellZone', 'refiner_max_cells': '_refinerMaxCells',
    'refiner_max_refinement': '_refinerMaxRefinement', 'refiner_interval': '_refinerInterval',
    'refiner_lower_level': '_refinerLowerLevel', 'refiner_upper_level': '_refinerUpperLevel',
    'refiner_buffer_layers': '_refinerBufferLayers', 'refiner_dump_level': '_refinerDumpLevel',
    'refiner_velocity_fields': '_refinerVelocityFields', 'refiner_regions': '_refinerRegions',
    'refiner_correct_fluxes': '_refinerCorrectFluxes', 'mesh_sequence_enabled': '_meshSequenceEnabled',
    'mesh_sequence_source': '_meshSequenceSource', 'mesh_sequence_label_format': '_meshSequenceLabelFormat',
    'mesh_times_target': '_meshTimesTarget',
    'mesh_sequence_times': '_meshSequenceTimes', 'zones': '_zonesText', 'zones_target': '_zonesTarget',
    'distributor_enabled': '_distributorEnabled', 'distributor_type': '_distributorType',
    'redistribution_interval': '_redistributionInterval', 'max_imbalance': '_maxImbalance',
    'multi_constraint': '_multiConstraint', 'distributor_libs': '_distributorLibs',
    'distributor_velocity_fields': '_distributorVelocityFields', 'mover_velocity_fields': '_moverVelocityFields',
}


def _values(self):
    """The panel as the plain dict of dynamic_mesh.topology.set (texts as typed)."""
    out = {}
    for key, name in _VALUE_WIDGETS.items():
        widget = getattr(self, name)
        if key in topology_rules.CHOICES:
            data = widget.currentData()
            out[key] = getattr(data, 'value', data) or topology_rules.CHOICES[key][0]
        elif key in topology_rules.FLAG_KEYS:
            out[key] = widget.isChecked()
        elif isinstance(widget, QPlainTextEdit):
            out[key] = widget.toPlainText()
        else:
            out[key] = widget.text()
    return out


def _validateByRule(self, dynamicMesh):
    topology_rules.validate_topology(dynamicMesh, topology_rules._merged(dynamicMesh, _values(self)))


def _applyByRule(self, dynamicMesh):
    topology_rules.apply_topology(dynamicMesh, _values(self))


_values.__name__ = _values.__qualname__ = 'values'
_validateByRule.__wrapped__ = TopologyToolsPanel.validate
_applyByRule.__wrapped__ = TopologyToolsPanel.apply
TopologyToolsPanel.values = _values
TopologyToolsPanel.validate = _validateByRule
TopologyToolsPanel.apply = _applyByRule

ZONE_LINE_HELP = topology_rules.ZONE_LINE_HELP
_zoneWords = topology_rules.zone_words
_applyZoneWords = topology_rules.apply_zone_words
formatZoneLine = topology_rules.format_zone_line
parseZoneLine = topology_rules.parse_zone_line
_requireMapping = topology_rules.require_mapping
_split_tokens = topology_rules.split_tokens
_parse_libs = topology_rules.parse_libs
topology_compatibility_messages = topology_rules.compatibility_messages


# AB1.TOPO (owner decision 2026-12-05: KEEP), at the tail (FF-H712): the panel applies as
# dynamic_mesh.topology.set does. When the panel's values differ from what the motion shows (the
# command is sent with them), the motion combinations OpenFOAM 13 cannot run are refused right after
# the panel, by the check ops.edit makes (rbd_rules.combination_refusals, e.g. the refiner with the
# multiValveEngine mover). Before, the GUI checked them only after the engine page had written its
# meshToMesh tick over the refused refiner, so a second Save stored meshToMesh and the user's refiner
# was dropped. Now the refused choice stays in the panel and every Save is refused until it changes.
_applyByRule_unchecked = TopologyToolsPanel.apply


def _applyChecked(self, dynamicMesh):
    from foamflow.commands.dynamic_mesh import rules
    from foamflow.commands.dynamic_mesh.rbd_rules import combination_refusals
    touched = _values(self) != topology_rules.topology_values(dynamicMesh)
    _applyByRule_unchecked(self, dynamicMesh)
    if touched:
        for text, reason, field in combination_refusals(dynamicMesh):
            raise rules.DynamicMeshInputError(text, field=field, reason=reason)


_applyChecked.__name__ = _applyChecked.__qualname__ = 'apply'
_applyChecked.__wrapped__ = _applyByRule_unchecked.__wrapped__
TopologyToolsPanel.apply = _applyChecked


# GW.6 lane A (widget audit out_D1 pages_setup/07_dynamic_mesh, owner decision 2026-12-07; module tail, FF-H712):
# the panel's rows go into four sub-groups, Topology changer, Mesh sequence, Generated zones and Load
# balancing. The controls are moved, not renamed; _setRowVisible finds the form a row is in now.
def _formOf(self, field):
    for form in (self._form,) + tuple(getattr(self, '_gw6Forms', ())):
        if form.getWidgetPosition(field)[0] >= 0:
            return form
    return self._form


def _setRowVisible_anyForm(self, field, visible):
    label = _formOf(self, field).labelForField(field)
    if label is not None:
        label.setVisible(visible)
    field.setVisible(visible)


TopologyToolsPanel._setRowVisible = _setRowVisible_anyForm

_TopologyToolsPanel_init_noGroups = TopologyToolsPanel.__init__


def _TopologyToolsPanel_init_gw6(self, parent=None):
    _TopologyToolsPanel_init_noGroups(self, parent)
    try:
        _groupTopologyRows(self)
    except Exception:  # noqa: BLE001 - the panel keeps its flat form rather than failing to open
        logging.getLogger(__name__).warning('GW.6 topology sub-groups not applied', exc_info=True)


def _groupTopologyRows(self):
    from foamflow.view.setup.gw6_regroup import take_row, add_row, group
    groups = (
        ('Topology changer', 'topologyChangerGroup', (
            self._topoType, self._meshToMeshTimes, self._topoRepeat, self._topoCycle, self._topoBegin,
            self._topoTimeDelta, self._topoVelocityFields, self._refinerField, self._refinerCellZone,
            self._refinerInterval, self._refinerLowerLevel, self._refinerUpperLevel, self._refinerBufferLayers,
            self._refinerMaxCells, self._refinerMaxRefinement, self._refinerDumpLevel,
            self._refinerVelocityFields, self._refinerRegions, self._refinerCorrectFluxes)),
        ('Mesh sequence', 'meshSequenceGroup', (
            self._meshSequenceEnabled, self._sequenceOptions, self._meshSequenceLocation,
            self._meshTimesTarget, self._meshSequenceTimes)),
        ('Generated zones', 'generatedZonesGroup', (self._zonesText, self._zonesTarget)),
        ('Load balancing', 'loadBalancingGroup', (
            self._distributorEnabled, self._distributorType, self._redistributionInterval, self._maxImbalance,
            self._multiConstraint, self._distributorLibs, self._distributorVelocityFields)),
    )
    built, forms = [], []
    for title, name, fields in groups:
        box, form = group(self, title, name)
        form.setHorizontalSpacing(10)
        form.setVerticalSpacing(FORM_ROW_SPACING)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        for field in fields:
            add_row(form, take_row(self._form, field))
        built.append(box)
        forms.append(form)
    self._gw6Forms = tuple(forms)
    mover = take_row(self._form, self._moverVelocityFields)
    compatibility = take_row(self._form, self._compatibilityLabel)
    for box in built:
        self._form.addRow(box)
    add_row(self._form, mover)
    add_row(self._form, compatibility)
    self._updateEnabledState()


_TopologyToolsPanel_init_gw6.__wrapped__ = _TopologyToolsPanel_init_noGroups
TopologyToolsPanel.__init__ = _TopologyToolsPanel_init_gw6
