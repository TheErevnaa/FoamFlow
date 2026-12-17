# -*- coding: utf-8 -*-
"""The Advanced group of the dedicated monitor dialogs (R2-fix5 GFOS).

It edits `MonitorBaseConfiguration.options`, which holds only what differs from the v13 default
(function_objects/monitor_options.py), so a monitor left alone writes what it always wrote.

  all kinds   MA-046  run times (list or (time, interval) pairs, repeat) for the `runTimes` write control
  all kinds   GAP-V06-22/23  startTime / endTime of the function object (timeControl.C:86-89)
  force       MA-048  binData, porosity, directForceDensity / fD; D-FMPH phase (multiphaseEuler)
  surface     MA-041, BFS-082, MA-047  face zone / patches selection, face-count and area columns, weight fields
  volume      BFS-082, MA-047  cell-count and volume columns, scaleFactor, weight fields
"""
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFormLayout, QGroupBox, QLabel, QLineEdit, QSpinBox, QWidget)  # noqa: F401

from foamflow.commands.monitors import options as opt


# the panel's rows, by the command's keys (the rules: commands/monitors/options.py)
_ROWS = {
    'run_times': '_times', 'run_frequencies': '_frequencies', 'run_repeat': '_repeat',
    'start_time': '_startTime', 'end_time': '_endTime', 'log': '_log',
    'bin_forces': '_bins', 'n_bin': '_nBin', 'bin_direction': '_binDirection', 'bin_cumulative': '_cumulative',
    'porosity': '_porosity', 'direct_force_density': '_directForce', 'fd': '_fD', 'phase': '_phase',
    'face_zone': '_faceZone', 'patches': '_patches', 'write_number_of_faces': '_writeFaces',
    'write_area': '_writeArea', 'weight_fields': '_weights',
    'write_number_of_cells': '_writeCells', 'write_volume': '_writeVolume', 'scale_factor': '_scale',
}


class MonitorOptionsPanel(QGroupBox):
    """kind is 'force', 'point', 'surface' or 'volume'."""

    def __init__(self, kind: str, parent=None):
        super().__init__(parent)
        self.setTitle(self.tr('Advanced'))
        self.setObjectName('monitorAdvanced')
        self._kind = kind
        self._form = QFormLayout(self)

        self._times = self._edit('runTimes', self.tr('Run Times'),
                                 self.tr('Times to write at, e.g. 0.1 0.5 1 (write control "Listed run times")'))
        self._frequencies = self._edit('runFrequencies', self.tr('Run Frequencies'),
                                       self.tr('time:interval pairs, e.g. 0:0.1 1:0.5 (used when Run Times is empty)'))
        self._repeat = self._check('runRepeat', self.tr('Repeat the frequencies'))
        self._startTime = self._edit('startTime', self.tr('Start Time'),
                                     self.tr('Run the function object from this time on (empty: from the start)'))
        self._endTime = self._edit('endTime', self.tr('End Time'),
                                   self.tr('Run the function object up to this time (empty: to the end)'))
        self._log = self._check('log', self.tr('Write the values to the solver log')) if kind != 'point' else None
        if kind == 'force':
            self._buildForce()
        elif kind == 'surface':
            self._buildSurface()
        elif kind == 'volume':
            self._buildVolume()

    # ---- builders -------------------------------------------------------- #
    def _edit(self, name, label, tip='') -> QLineEdit:
        edit = QLineEdit(self)
        edit.setObjectName(name)
        edit.setToolTip(tip)
        self._form.addRow(label, edit)
        return edit

    def _check(self, name, label) -> QCheckBox:
        box = QCheckBox(label, self)
        box.setObjectName(name)
        self._form.addRow(box)
        return box

    def _buildForce(self):  # forcesBase.C:62-65,644-653,690,700-752
        self._bins = self._check('binForces', self.tr('Bin the force along a direction'))
        self._nBin = QSpinBox(self)
        self._nBin.setObjectName('nBin')
        self._nBin.setRange(2, 10000)
        self._nBin.setValue(10)
        self._form.addRow(self.tr('Number of bins'), self._nBin)
        self._binDirection = self._edit('binDirection', self.tr('Bin direction'))
        self._binDirection.setText('1 0 0')
        self._cumulative = self._check('binCumulative', self.tr('Cumulative bins'))
        self._porosity = self._check('porosity', self.tr('Include porosity forces'))
        self._directForce = self._check('directForceDensity', self.tr('Use a force density field instead of p and viscous stress'))
        self._fD = self._edit('fD', self.tr('Force density field'))
        self._fD.setText('fD')
        self._bins.toggled.connect(lambda on: [w.setEnabled(on) for w in (self._nBin, self._binDirection, self._cumulative)])
        self._directForce.toggled.connect(self._fD.setEnabled)
        self._bins.toggled.emit(False)
        self._directForce.toggled.emit(False)
        # D-FMPH: on a multiphaseEuler case v13 forces needs the phase whose U, rho and alpha it uses
        # (forcesBase.C:658-680); Automatic writes the continuous phase. Off on every other case.
        self._phase = QComboBox(self)
        self._phase.setObjectName('forcePhase')
        self._phase.setToolTip(self.tr('multiphaseEuler: the phase whose force is reported (phase, U.<phase>, '
                                       'rho.<phase>; the pressure p is shared)'))
        self._form.addRow(self.tr('Phase'), self._phase)
        self.setPhases(self._casePhases())
        self._directForce.toggled.connect(lambda on: self._phase.setEnabled(not on and self._phase.count() > 1))

    @staticmethod
    def _casePhases() -> list:
        from foamflow.openfoam.function_objects.forces import multiphaseForcePhases
        try:
            from foamflow.coredb.coredb_reader import CoreDBReader
            regions = CoreDBReader().getRegions()
        except Exception:                                       # noqa: BLE001  no project open
            return []
        for rname in regions:
            if phases := multiphaseForcePhases(rname):
                return phases
        return []

    def setPhases(self, phases: list) -> None:
        """The Phase choices: Automatic (the continuous phase) and the case's phases."""
        keep = self._phase.currentData() or ''
        self._phase.clear()
        self._phase.addItem(self.tr('Automatic ({0})').format(phases[0]) if phases else self.tr('Automatic'), '')
        for name in phases:
            self._phase.addItem(name, name)
        self._phase.setEnabled(bool(phases))
        self._setPhase(keep)

    def _setPhase(self, value: str) -> None:
        value = str(value or '')
        index = self._phase.findData(value)
        if index < 0:                       # a stored phase the case no longer has: shown, Generate warns
            self._phase.addItem(value, value)
            index = self._phase.count() - 1
        self._phase.setCurrentIndex(index)

    def _buildSurface(self):  # surfaceFieldValue.C:59-66,550-551,619-632,665-672
        self._faceZone = self._edit('faceZone', self.tr('Face zone'),
                                    self.tr('Use this face zone instead of the selected boundary'))
        self._patches = self._edit('patches', self.tr('Patches'),
                                   self.tr('Several patches (names or regular expressions) instead of the selected boundary'))
        self._writeFaces = self._check('writeNumberOfFaces', self.tr('Write number of faces'))
        self._writeArea = self._check('writeArea', self.tr('Write area'))
        self._weights = self._edit('weightFields', self.tr('Weight fields'), self.tr('One or more fields, e.g. rho phi'))
        self._faceZone.textChanged.connect(lambda text: self._patches.setEnabled(not text.strip()))  # only the face zone is written when set

    def _buildVolume(self):  # volFieldValue.C:209-210,251-262
        self._writeCells = self._check('writeNumberOfCells', self.tr('Write number of cells'))
        self._writeVolume = self._check('writeVolume', self.tr('Write volume'))
        self._scale = self._edit('scaleFactor', self.tr('Scale factor'))
        self._scale.setText('1')
        self._weights = self._edit('weightFields', self.tr('Weight fields'), self.tr('One or more fields, e.g. rho'))

    # ---- write control --------------------------------------------------- #
    def bindWriteControl(self, combo) -> None:
        """Show the run-time widgets only for the 'runTimes' write control."""
        def update(_=0):
            on = combo.currentData() == 'runTimes'
            for w in (self._times, self._frequencies, self._repeat):
                w.setEnabled(on)
        combo.currentIndexChanged.connect(update)
        update()

    # ---- options <-> widgets --------------------------------------------- #
    def values(self) -> dict:
        """Every row of this kind, as typed."""
        out = {}
        for key in opt.advanced_defaults(self._kind):
            w = getattr(self, _ROWS[key])
            out[key] = (w.isChecked() if isinstance(w, QCheckBox) else w.value() if isinstance(w, QSpinBox)
                        else (w.currentData() or '') if isinstance(w, QComboBox) else w.text())
        return out

    def setValues(self, values: dict) -> None:
        for key, value in values.items():
            w = getattr(self, _ROWS[key])
            if isinstance(w, QCheckBox):
                w.setChecked(bool(value))
            elif isinstance(w, QSpinBox):
                w.setValue(int(value))
            elif isinstance(w, QComboBox):
                self._setPhase(value)
            else:
                w.setText(str(value))

    def load(self, options: dict) -> None:
        self.setValues(opt.advanced_values(self._kind, options))

    def read(self, writeControl: str = 'timeStep') -> dict:
        """The options that differ from the v13 default; ValueError for text that is not a valid entry."""
        return opt.read_advanced(self._kind, writeControl, self.values())


def addMonitorOptions(ui, kind: str, writeControlCombo) -> MonitorOptionsPanel:
    """Put the Advanced group into the dialog's monitor box, above its button row."""
    panel = MonitorOptionsPanel(kind, ui.monitor)
    layout = ui.monitor.layout()
    index = layout.count()
    ok = getattr(ui, 'ok', None)
    if ok is not None:
        holder = ok
        while holder is not None and layout.indexOf(holder) < 0:
            holder = holder.parentWidget()
        if holder is not None:
            index = layout.indexOf(holder)
    layout.insertWidget(index, panel)
    panel.bindWriteControl(writeControlCombo)
    return panel
