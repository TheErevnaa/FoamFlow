# -*- coding: utf-8 -*-
"""Option groups of the Function Object monitor dialog (R2-fix5 GFOS).

  AverageOptions  BFS-079  fieldAverage.C:216-230, fieldAverageItemIO.C:54-56
  StreamLineGroup MA-040   streamlines.C:110-170 and the sampledSet seeds
"""
from PySide6.QtWidgets import QCheckBox, QComboBox, QFormLayout, QGroupBox, QLineEdit, QWidget

from foamflow.commands.monitors import options as opt
from foamflow.openfoam.function_objects.collateral_fields import STREAMLINE_DIRECTIONS


_AVERAGE_ROWS = {'base': 'base', 'window': 'window', 'window_name': 'windowName',
                 'restart_on_restart': 'restartOnRestart', 'restart_on_output': 'restartOnOutput',
                 'periodic_restart': 'periodicRestart', 'restart_period': 'restartPeriod',
                 'mean_off_fields': 'meanOff', 'prime2_mean_fields': 'prime2On'}
_STREAM_ROWS = {'seed_type': 'seed', 'start': 'start', 'end': 'end', 'points': 'points', 'ordered': 'ordered',
                'centre': 'centre', 'radius': 'radius', 'patches': 'patches', 'n_points': 'nPoints',
                'track_mode': 'trackMode', 'track_value': 'trackValue', 'life_time': 'lifeTime',
                'direction': 'direction', 'write_age': 'writeAge', 'outside': 'outside', 'velocity': 'velocity'}


def _get(widget):
    if isinstance(widget, QCheckBox):
        return widget.isChecked()
    if isinstance(widget, QComboBox):
        return widget.currentData()
    return widget.text()


def _set(widget, value) -> None:
    if isinstance(widget, QCheckBox):
        widget.setChecked(bool(value))
    elif isinstance(widget, QComboBox):
        widget.setCurrentIndex(max(0, widget.findData(value)))
    else:
        widget.setText(str(value))


class AverageOptions(QWidget):
    """Window, restarts, base and per-field switches of fieldAverage, put into the Averaging group."""

    def __init__(self, parent=None):
        super().__init__(parent)
        form = QFormLayout(self)
        form.setContentsMargins(0, 0, 0, 0)
        self.base = QComboBox(self)
        self.base.setObjectName('averageBase')
        for value, text in opt.AVERAGE_BASES:
            self.base.addItem(self.tr(text), value)
        self.window = QLineEdit(self)
        self.window.setObjectName('averageWindow')
        self.window.setPlaceholderText(self.tr('empty = average since the start'))
        self.windowName = QLineEdit(self)
        self.windowName.setObjectName('averageWindowName')
        self.restartOnRestart = QCheckBox(self.tr('Restart the average on a restart of the run'), self)
        self.restartOnRestart.setObjectName('restartOnRestart')
        self.restartOnOutput = QCheckBox(self.tr('Restart the average at every write'), self)
        self.restartOnOutput.setObjectName('restartOnOutput')
        self.periodicRestart = QCheckBox(self.tr('Restart the average periodically'), self)
        self.periodicRestart.setObjectName('periodicRestart')
        self.restartPeriod = QLineEdit(self)
        self.restartPeriod.setObjectName('restartPeriod')
        self.meanOff = QLineEdit(self)
        self.meanOff.setObjectName('meanOffFields')
        self.meanOff.setToolTip(self.tr('Fields listed here are not averaged themselves (mean off)'))
        self.prime2On = QLineEdit(self)
        self.prime2On.setObjectName('prime2MeanFields')
        self.prime2On.setToolTip(self.tr('Fields listed here also get their fluctuations averaged'))
        form.addRow(self.tr('Average over'), self.base)
        form.addRow(self.tr('Moving window'), self.window)
        form.addRow(self.tr('Window name'), self.windowName)
        form.addRow(self.restartOnRestart)
        form.addRow(self.restartOnOutput)
        form.addRow(self.periodicRestart)
        form.addRow(self.tr('Restart period'), self.restartPeriod)
        form.addRow(self.tr('Fields without mean'), self.meanOff)
        form.addRow(self.tr('Fields with fluctuations'), self.prime2On)
        self.periodicRestart.toggled.connect(self.restartPeriod.setEnabled)
        self.restartPeriod.setEnabled(False)

    def values(self) -> dict:
        return {key: _get(getattr(self, name)) for key, name in _AVERAGE_ROWS.items()}

    def setValues(self, values: dict) -> None:
        for key, value in values.items():
            if key in _AVERAGE_ROWS:
                _set(getattr(self, _AVERAGE_ROWS[key]), value)

    def load(self, options: dict) -> None:
        self.setValues(opt.average_values(options))

    def read(self) -> dict:
        """Only what differs from the monitor's default; ValueError for text that is not a number."""
        return opt.read_average(self.values())


class StreamLineGroup(QGroupBox):
    """Seed set, track length, age and outside switches of a streamlines monitor."""

    def __init__(self, parent=None):
        super().__init__(self.tr('Streamlines'), parent)
        self.setObjectName('streamLineGroup')
        form = QFormLayout(self)
        self.seed = QComboBox(self)
        self.seed.setObjectName('seedType')
        for value, text in opt.SEED_TYPES:
            self.seed.addItem(self.tr(text), value)
        self.start = QLineEdit('0 0 0', self)
        self.start.setObjectName('seedStart')
        self.end = QLineEdit('1 0 0', self)
        self.end.setObjectName('seedEnd')
        self.points = QLineEdit(self)
        self.points.setObjectName('seedPoints')
        self.points.setToolTip(self.tr('Points as x y z separated by semicolons'))
        self.ordered = QCheckBox(self.tr('Points are in order'), self)
        self.ordered.setObjectName('seedOrdered')
        self.centre = QLineEdit('0 0 0', self)
        self.centre.setObjectName('seedCentre')
        self.radius = QLineEdit('1', self)
        self.radius.setObjectName('seedRadius')
        self.patches = QLineEdit(self)
        self.patches.setObjectName('seedPatches')
        self.nPoints = QLineEdit('10', self)
        self.nPoints.setObjectName('seedNPoints')
        self.trackMode = QComboBox(self)
        self.trackMode.setObjectName('trackMode')
        for value, text in opt.TRACK_MODES:
            self.trackMode.addItem(self.tr(text), value)
        self.trackValue = QLineEdit('5', self)
        self.trackValue.setObjectName('trackValue')
        self.lifeTime = QLineEdit('10000', self)
        self.lifeTime.setObjectName('lifeTime')
        self.direction = QComboBox(self)
        self.direction.setObjectName('trackDirection')
        for name in STREAMLINE_DIRECTIONS:
            self.direction.addItem(name, name)
        self.writeAge = QCheckBox(self.tr('Write the age of each streamline point'), self)
        self.writeAge.setObjectName('writeAge')
        self.writeAge.setChecked(True)
        self.outside = QCheckBox(self.tr('Track outside the domain'), self)
        self.outside.setObjectName('outside')
        self.velocity = QLineEdit('U', self)
        self.velocity.setObjectName('trackVelocity')
        self.velocity.setToolTip(self.tr('The vector field the streamlines follow, for example U, U.water or '
                                         'reconstruct(phi)'))
        self._rows = {}
        form.addRow(self.tr('Velocity field'), self.velocity)
        form.addRow(self.tr('Seed'), self.seed)
        for key, label, widget in (
                ('lineUniform', self.tr('Line start'), self.start), ('lineUniform', self.tr('Line end'), self.end),
                ('points', self.tr('Points'), self.points), ('points', '', self.ordered),
                ('sphereRandom', self.tr('Sphere centre'), self.centre),
                ('sphereRandom', self.tr('Sphere radius'), self.radius),
                ('boundaryRandom', self.tr('Boundaries'), self.patches)):
            self._rows.setdefault(key, []).append(widget)
            form.addRow(label, widget) if label else form.addRow(widget)
        form.addRow(self.tr('Number of seeds'), self.nPoints)
        form.addRow(self.tr('Track step'), self.trackMode)
        form.addRow(self.tr('Sub-cycles / track length'), self.trackValue)
        form.addRow(self.tr('Life time (steps)'), self.lifeTime)
        form.addRow(self.tr('Direction'), self.direction)
        form.addRow(self.writeAge)
        form.addRow(self.outside)
        from foamflow.view.widgets.xyz_boxes import PointsTable, replaceField
        for edit in (self.start, self.end, self.centre):
            replaceField(edit, unit='m', separator=' ')
        replaceField(self.points, unit='m', make=PointsTable)
        self.seed.currentIndexChanged.connect(self._seedChanged)
        self._seedChanged()

    def _seedChanged(self, _=0):
        current = self.seed.currentData()
        for key, widgets in self._rows.items():
            for w in widgets:
                w.setEnabled(key == current)
        self.nPoints.setEnabled(current != 'points')

    def values(self) -> dict:
        return {key: _get(getattr(self, name)) for key, name in _STREAM_ROWS.items()}

    def setValues(self, values: dict) -> None:
        for key, value in values.items():
            _set(getattr(self, _STREAM_ROWS[key]), value)

    def load(self, options: dict) -> None:
        self.setValues(opt.streamline_values(options))

    def read(self) -> dict:
        """Streamline options; the defaults of the static template (see applyStreamLineOptions) are not stored."""
        return opt.read_streamline(self.values())
