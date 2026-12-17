#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""Mesh strip (WP-35): TB-BOT content on non-Results pages.

cells / patches / 2D indicator, quality chip (last parsed checkMesh), Repair..., colour-by-quality
select, units, selection.  Read-only: counts come from the last checkMesh result or, before any
check, from the polyMesh headers of the case.  Nothing here edits the case.

Signals (the coordinator wires them):
- ``repairRequested()``: open the WP-35b repair dialog;
- ``qualityRequested()``: the chip was clicked, open the quality dialog;
- ``colorByQualityChanged(key)``: key in ``COLOR_BY``.  FA-A15-9: the chooser is HIDDEN.  No code
  colours the mesh by quality, and OpenFOAM 13 checkMesh writes no per-cell quality fields to
  colour by (checkMesh.C:93-150 has no -writeFields).  FA-A15-10: the Selection label is hidden
  too, as no picker feeds setSelection.
"""

from PySide6.QtCore import Signal
from PySide6.QtGui import QFontMetrics
from PySide6.QtWidgets import (QComboBox, QFrame, QHBoxLayout, QLabel, QPushButton, QSizePolicy,
                               QToolButton, QWidget)

from foamflow.view.theming import status_colors as sc
from foamflow.view.main_window.menu.mesh import check_mesh_parser as cmp

#: key -> label (mockup MQC); also the field checkMesh -writeFields must write for it.
COLOR_BY = {
    'none': ('None', None),
    'nonOrtho': ('Non-orthogonality [deg]', 'nonOrthoAngle'),
    'skew': ('Skewness', 'skewness'),
    'ar': ('Aspect ratio', 'aspectRatio'),
    'vr': ('Volume ratio (neighbour)', 'cellVolumeRatio'),
    'det': ('Cell determinant', 'cellDeterminant'),
}


STRIP_H = 24


class MeshStrip(QFrame):
    repairRequested = Signal()
    qualityRequested = Signal()
    colorByQualityChanged = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName('shell.meshStrip')
        h = QHBoxLayout(self)
        h.setContentsMargins(8, 0, 8, 0)
        self.setFixedHeight(STRIP_H)      # a status-bar row, not a bar of its own

        self._cells = self._label('shell.meshStrip.cells')
        self._patches = self._label('shell.meshStrip.patches')
        self._dim = self._label('shell.meshStrip.dimension')
        self._chip = QToolButton()
        self._chip.setObjectName('shell.meshStrip.quality')
        self._chip.setAutoRaise(True)
        self._chip.clicked.connect(self.qualityRequested)
        self._repair = QPushButton(self.tr('Repair...'))
        self._repair.setObjectName('shell.meshStrip.repair')
        self._repair.setProperty('shellText', True)   # a text button in the chrome bar: never
        self._repair.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)  # squeezed
        self._repair.setFixedHeight(STRIP_H - 2)
        self._repair.clicked.connect(self.repairRequested)
        self._colorBy = QComboBox()
        self._colorBy.setObjectName('shell.meshStrip.colorBy')
        self._colorBy.setFixedHeight(STRIP_H - 2)
        for key, (label, _f) in COLOR_BY.items():
            self._colorBy.addItem(label, key)
        # UI-B-020: the chooser gives way in a narrow bar; the opened list keeps the whole names
        self._colorBy.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._colorBy.setMinimumContentsLength(6)
        self._colorBy.view().setMinimumWidth(
            max(self._colorBy.fontMetrics().horizontalAdvance(label) for label, _f in COLOR_BY.values()) + 40)
        self._colorBy.currentIndexChanged.connect(
            lambda _i: self.colorByQualityChanged.emit(self.colorBy()))
        self._units = self._label('shell.meshStrip.units')
        self._selection = self._label('shell.meshStrip.selection')
        self._selection.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)

        self._colorByLabel = QLabel(self.tr('Colour by'))
        self._colorByLabel.setObjectName('shell.meshStrip.colorByLabel')
        for w in (self._cells, self._patches, self._dim, self._chip, self._repair,
                  self._colorByLabel, self._colorBy, self._units):
            h.addWidget(w)
        h.addWidget(self._selection, 1)   # last to give way, and the tail of the bar
        # V-02: what a narrow bar drops, most important first (the quality chip always stays)
        self._optional = ((self._cells,), (self._repair,), (self._patches,), (self._dim,),
                          (self._units,))   # FA-A15-9: colour-by is not offered (no backend)

        self._counts = {}
        self.setUnits('m')
        self.setSelection(''); self._selection.hide(); self._colorByLabel.hide(); self._colorBy.hide()  # noqa: E702 FA-A15-9/10
        self.setCounts(None, None, None)
        self.setResult(cmp.lastResult())
        cmp.subscribe(self.setResult)

    # ---- V-02: a narrow bar shortens the strip instead of widening the window ----------
    def _itemWidth(self, widgets):
        spacing = max(0, self.layout().spacing())
        return sum(w.sizeHint().width() + spacing for w in widgets)

    def _baseWidth(self):
        m = self.layout().contentsMargins()
        spacing = max(0, self.layout().spacing())
        return m.left() + m.right() + self._chip.sizeHint().width() + spacing

    def sizeHint(self):
        """The whole strip, whatever is hidden now (so the status bar's fit is stable)."""
        hint = super().sizeHint()
        hint.setWidth(self._baseWidth() + sum(self._itemWidth(g) for g in self._optional))
        return hint

    def minimumSizeHint(self):
        """Only the quality chip: the rest gives way (see `_compact`)."""
        hint = super().minimumSizeHint()
        hint.setWidth(self._baseWidth())
        return hint

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._compact(event.size().width())

    def _compact(self, width):
        """Show the optional items, most important first, while they fit in `width`."""
        used = self._baseWidth()
        fits = True
        for group in self._optional:
            need = self._itemWidth(group)
            fits = fits and used + need <= width
            if fits:
                used += need
            for w in group:
                w.setVisible(fits)
        # the elastic tail: shown only while there is room for more than its caption
        room = width - used - max(0, self.layout().spacing())
        self._selection.setVisible(False and   # FA-A15-10: no picker feeds the selection
            room >= self._selection.fontMetrics().horizontalAdvance(self.tr('Selection: none')))

    def hiddenItems(self):
        """Object names of the optional items the strip has dropped for lack of room."""
        return [w.objectName() for g in self._optional for w in g if w.isHidden()]

    def _label(self, name):
        lab = QLabel()
        lab.setObjectName(name)
        return lab

    # ---- data in ------------------------------------------------------------------------
    def setCounts(self, cells, patches, is2D):
        self._counts = dict(cells=cells, patches=patches, is2D=is2D)
        self._cells.setText(self.tr('%s cells') % (format(cells, ',') if cells is not None else '-'))
        self._patches.setText(self.tr('%s patches') % (patches if patches is not None else '-'))
        self._dim.setText('' if is2D is None else (self.tr('2D') if is2D else self.tr('3D')))

    def counts(self):
        return dict(self._counts)

    def setResult(self, res):
        """Show the parsed checkMesh result (None clears the chip to 'not checked')."""
        q = res.quality if res is not None else 'unknown'
        text = res.summaryText() if res is not None else self.tr('not checked')
        if res is not None and res.cells:
            self.setCounts(res.cells, res.patches or self._counts.get('patches'),
                           res.is2D if res.is2D is not None else self._counts.get('is2D'))
        color = {'ok': sc.success, 'warn': sc.warning, 'failed': sc.danger}.get(q, sc.muted)()
        self._chip.setText(text)
        # UI-B-020: its own sheet, as the chrome's 14 px min-width beats setMinimumWidth
        bold = self._chip.font()
        bold.setBold(True)
        width = QFontMetrics(bold).horizontalAdvance(text) + 16
        self._chip.setProperty('quality', q)
        self._chip.setStyleSheet('QToolButton { color: %s; font-weight: bold; min-width: %dpx; }' % (color, width))
        self._chip.setToolTip(self.tr('Quality from the last checkMesh. Click for the table.'))

    def quality(self):
        return self._chip.property('quality')

    def chipText(self):
        return self._chip.text()

    def refreshFromCase(self, case=None):
        """Counts from constant/polyMesh headers (read-only). ``case`` defaults to the open case."""
        if case is None:
            try:
                from foamflow.openfoam.file_system import FileSystem
                case = FileSystem.caseRoot()
            except Exception:   # noqa: BLE001 - no case open
                case = None
        info = cmp.readPolyMeshSummary(case) if case is not None else {}
        if info:
            self.setCounts(info.get('cells'), info.get('patches'), info.get('is2D'))
        else:
            self.setCounts(None, None, None)
        return info

    def connectFacade(self, facade=None):
        """Refresh the counts when the mesh or the case changes (WorkflowAPIFacade signals)."""
        if facade is None:
            from foamflow.services.workflow_api_facade import WorkflowAPIFacade
            facade = WorkflowAPIFacade.instance()
        facade.mesh_state_changed.connect(lambda _s: self.refreshFromCaseOffThread())
        # T3-29: a check belongs to the mesh it ran on; another case starts unchecked
        facade.case_loaded.connect(lambda _n: (cmp.publishResult(None), self.refreshFromCaseOffThread()))
        facade.case_cleared.connect(lambda: (cmp.publishResult(None), self.refreshFromCaseOffThread()))

    def setUnits(self, text):
        self._units.setText(self.tr('Units: %s') % text)

    def setSelection(self, text):
        self._selection.setText(self.tr('Selection: %s') % (text or self.tr('none')))
        self._selection.setToolTip(self._selection.text())   # the label may be clipped

    def colorBy(self):
        return self._colorBy.currentData()

    def closeEvent(self, event):
        cmp.unsubscribe(self.setResult)
        super().closeEvent(event)

    def setSolverRunning(self, running):
        """FA-A14-9: Repair and Quality follow the solver like the Mesh menu (no mesh edit under a run)."""
        for w in (self._repair, self._chip):
            w.setEnabled(not running)
        self._repair.setToolTip(self.tr('Not while the solver runs.') if running else '')


# R11.14 A2 a23x (FF-1116t): the facade signals arrive on the GUI thread during project open;
# the first open of a large owner file (virus scan of a freshly written 100 MB file) kept the
# window waiting.  With a running event loop the header is read in a worker thread and the
# counts land on the loop (a later refresh wins); without one (tests, tools) the read stays
# synchronous, as before.  Appended so no register-cited line moves.
def refreshFromCaseOffThread(self, case=None):
    import asyncio
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return self.refreshFromCase(case)
    if case is None:
        try:
            from foamflow.openfoam.file_system import FileSystem
            case = FileSystem.caseRoot()
        except Exception:   # noqa: BLE001 - no case open
            case = None
    if case is None:
        return self.refreshFromCase(case)
    token = object()
    self._countsToken = token

    async def read():
        info = await asyncio.to_thread(cmp.readPolyMeshSummary, case)
        from shiboken6 import isValid
        if getattr(self, '_countsToken', None) is not token or not isValid(self):
            return
        if info:
            self.setCounts(info.get('cells'), info.get('patches'), info.get('is2D'))
        else:
            self.setCounts(None, None, None)

    from foamflow.core_utils.tasks import spawn
    spawn(read(), owner=self, name='mesh strip counts')
    return None


MeshStrip.refreshFromCaseOffThread = refreshFromCaseOffThread
_refreshFromCaseNow = MeshStrip.refreshFromCase


def _refreshFromCaseCancellingPending(self, case=None):
    self._countsToken = None        # a synchronous refresh is newer than any pending read
    return _refreshFromCaseNow(self, case)


MeshStrip.refreshFromCase = _refreshFromCaseCancellingPending
