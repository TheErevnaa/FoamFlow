# -*- coding: utf-8 -*-
"""Event timeline of a moving-body remesh run, for the Results workspace (WP8.4).

Three groups, top to bottom: Run (state, counts, cost, the named-stop explanation with the setting to change),
Events (one row per remesh event: time, trigger, attempts, quality, conservation, cost) and Selected event (the
attempts, the conservation numbers, the transfer facts and the remedies of the row picked). The data is
``remesh/events.jsonl`` read by ``services.dynamic_mesh.remesh.event_timeline``; the panel reloads itself while it
is visible and the file changes, so it follows a run in progress.
"""
from __future__ import annotations

import logging

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView, QToolButton, QFileDialog, QGroupBox, QHBoxLayout, QHeaderView, QLabel, QMessageBox, QPushButton,
    QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from foamflow.services.dynamic_mesh.remesh import event_timeline

logger = logging.getLogger(__name__)

COLUMNS = ('Event', 'Time', 'Result', 'Trigger', 'Attempts', 'Quality after', 'Conservation', 'Cost (s)')
POLL_MS = 3000
#: status of an event -> theming token of its colour (the same words are in the Result column and in the legend)
STATUS_TOKENS = {'accepted': 'status.success.text', 'above_target': 'status.warning.text',
                 'rejected': 'status.danger.text', 'stopped': 'accent'}


#: RUN_STATUS.json state -> plain words for the headline (every state run_controller writes)
STATE_WORDS = {'running': 'Running', 'finished': 'Finished', 'stopped': 'Stopped by you',
               'failed': 'Stopped with an error', 'refused': 'Not started: the case was refused'}


def default_bundle_name(case_dir) -> str:
    """The file name write_bundle gives the bundle now (diagnostics_<state>_<stamp>.zip), offered by the save dialog
    before anything is written."""
    import time
    from foamflow.services.dynamic_mesh.remesh import diagnostics, run_controller
    try:
        status = run_controller.read_status(str(case_dir)) or {}
    except Exception:       # noqa: BLE001 - a name suggestion only
        status = {}
    return f'{diagnostics.BUNDLE_PREFIX}{status.get("state") or "run"}_{time.strftime("%Y%m%d_%H%M%S")}.zip'


def headline_state(summ) -> str:
    if not summ.state:
        return 'No run recorded'
    if summ.state == 'named_stop':
        kind = summ.stop.kind if summ.stop is not None else ''
        return 'Stopped on a named stop' + (f' ({kind})' if kind else '')
    return STATE_WORDS.get(summ.state, summ.state[:1].upper() + summ.state[1:].replace('_', ' '))


def status_color(status: str) -> str:
    from foamflow.view.theming import status_colors
    return status_colors.token(STATUS_TOKENS[status])


def _fmt(v, nd=3):
    return '-' if v is None else f'{v:.{nd}g}'


def quality_text(row) -> str:
    q = row.quality
    parts = [f'{label} {_fmt(q[k])}' for k, label in event_timeline.QUALITY_KEYS if k in q]
    if row.mesh_ok is False:
        parts.append('checkMesh FAILED')
    return ', '.join(parts) or '-'


def conservation_text(row) -> str:
    if row.conservation:
        return f'worst {row.conservation_worst:.2e} ({len(row.conservation)} quantities)'
    if row.volume_mismatch is not None:
        return f'volume mismatch {row.volume_mismatch:.2e}'
    return '-'


class RemeshTimelinePanel(QWidget):
    bundleWritten = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName('remeshTimelinePanel')
        self._case = ''
        self._rows = []
        self._marker = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(8)

        title = QLabel(self.tr('Remesh events'), self)
        font = title.font()
        font.setBold(True)
        font.setPointSize(font.pointSize() + 1)
        title.setFont(font)
        layout.addWidget(title)

        run = QGroupBox(self.tr('Run'), self)
        run.setObjectName('remeshTimelineRunGroup')
        rl = QVBoxLayout(run)
        self._runLabel = QLabel('', run)
        self._runLabel.setObjectName('remeshTimelineRunLabel')
        self._runLabel.setWordWrap(True)
        self._stopLabel = QLabel('', run)
        self._stopLabel.setObjectName('remeshTimelineStopLabel')
        self._stopLabel.setWordWrap(True)
        self._stopLabel.setTextFormat(Qt.TextFormat.RichText)
        rl.addWidget(self._runLabel)
        rl.addWidget(self._stopLabel)
        buttons = QHBoxLayout()
        self._bundleButton = QPushButton(self.tr('Save diagnostics bundle...'), run)
        self._bundleButton.setObjectName('remeshTimelineBundleButton')
        self._bundleButton.setToolTip(self.tr(
            'A zip with the events, the failing candidate logs, the settings and the runner state '
            '(size capped), to send when a run stops and the cause is not clear.'))
        self._bundleButton.clicked.connect(self.saveBundleAs)
        self._refreshButton = QPushButton(self.tr('Refresh'), run)
        self._refreshButton.setObjectName('remeshTimelineRefreshButton')
        self._refreshButton.clicked.connect(lambda: self.reload(force=True))
        buttons.addWidget(self._bundleButton)
        buttons.addWidget(self._refreshButton)
        buttons.addStretch(1)
        rl.addLayout(buttons)
        layout.addWidget(run)

        events = QGroupBox(self.tr('Events'), self)
        events.setObjectName('remeshTimelineEventsGroup')
        el = QVBoxLayout(events)
        self._table = QTableWidget(0, len(COLUMNS), events)
        self._table.setObjectName('remeshTimelineTable')
        self._table.setHorizontalHeaderLabels([self.tr(c) for c in COLUMNS])
        self._table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self._table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self._table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self._table.horizontalHeader().setStretchLastSection(True)
        self._table.setMinimumHeight(150)
        self._table.itemSelectionChanged.connect(self._showSelected)
        el.addWidget(self._table)
        self._legend = QLabel('', events)
        self._legend.setObjectName('remeshTimelineLegend')
        self._legend.setWordWrap(True)
        self._legend.setTextFormat(Qt.TextFormat.RichText)
        el.addWidget(self._legend)
        self._stopsToggle = QToolButton(events)
        self._stopsToggle.setObjectName('remeshTimelineStopsToggle')
        self._stopsToggle.setText(self.tr('What do the stops mean?'))
        self._stopsToggle.setCheckable(True)
        self._stopsToggle.setArrowType(Qt.ArrowType.RightArrow)
        self._stopsToggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self._stopsGuide = QLabel('', events)
        self._stopsGuide.setObjectName('remeshTimelineStopsGuide')
        self._stopsGuide.setWordWrap(True)
        self._stopsGuide.setTextFormat(Qt.TextFormat.RichText)
        self._stopsGuide.setVisible(False)
        self._stopsToggle.toggled.connect(self._toggleStops)
        el.addWidget(self._stopsToggle)
        el.addWidget(self._stopsGuide)
        layout.addWidget(events, 1)

        sel = QGroupBox(self.tr('Selected event'), self)
        sel.setObjectName('remeshTimelineSelectedGroup')
        sl = QVBoxLayout(sel)
        self._detail = QLabel(self.tr('Select an event to see its attempts and numbers.'), sel)
        self._detail.setObjectName('remeshTimelineDetailLabel')
        self._detail.setWordWrap(True)
        self._detail.setTextFormat(Qt.TextFormat.RichText)
        sl.addWidget(self._detail)
        layout.addWidget(sel)

        self._restyle()
        try:
            from foamflow.view.theming.theme_manager import themeManager
            themeManager.themeChanged.connect(self._restyle)
        except Exception:
            logger.debug('Remesh timeline: no theme manager', exc_info=True)
        self._timer = QTimer(self)
        self._timer.setInterval(POLL_MS)
        self._timer.timeout.connect(self._poll)

    # -- legend and colours -------------------------------------------------
    def _toggleStops(self, on: bool) -> None:
        self._stopsGuide.setVisible(on)
        self._stopsToggle.setArrowType(Qt.ArrowType.DownArrow if on else Qt.ArrowType.RightArrow)

    def _restyle(self, *_):
        parts = [f'<span style="color:{status_color(k)}"><b>&#9632; {word}</b></span> {meaning}'
                 for k, word, meaning in event_timeline.STATUS_LEGEND]
        self._legend.setText('<br>'.join(parts))
        items = ''.join(f'<li><b>{title}</b> (<code>{kind}</code>): {plain} Change: {first}.</li>'
                        for kind, title, plain, first in event_timeline.named_stops.catalogue())
        self._stopsGuide.setText('A named stop ends the run in a controlled way at the last accepted event. '
                                 'After you change the setting, run again to continue.<ul>' + items + '</ul>')
        for i, r in enumerate(self._rows):
            for j in range(self._table.columnCount()):
                it = self._table.item(i, j)
                if it is not None:
                    it.setForeground(QColor(status_color(r.status)))

    # -- data -------------------------------------------------------------
    def bind(self, case_dir) -> None:
        self._case = str(case_dir or '')
        self.reload(force=True)

    def rows(self) -> list:
        return list(self._rows)

    def reload(self, force: bool = False) -> None:
        if not self._case:
            self._rows = []
            self._fill([], {})
            return
        marker = (event_timeline.events_mtime(self._case), event_timeline.read_status(self._case).get('state'))
        if not force and marker == self._marker:
            return
        self._marker = marker
        self._rows = event_timeline.load(self._case)
        self._fill(self._rows, event_timeline.read_status(self._case))

    def _poll(self):
        if self.isVisible():
            try:
                self.reload()
            except Exception:
                logger.debug('Remesh timeline poll failed', exc_info=True)

    def showEvent(self, ev):
        self._timer.start()
        super().showEvent(ev)

    def hideEvent(self, ev):
        self._timer.stop()
        super().hideEvent(ev)

    def _fill(self, rows, status) -> None:
        summ = event_timeline.summarise(rows, status)
        state = headline_state(summ)
        self._runLabel.setText(self.tr(
            '{state}. {n} event{ns}: {a} accepted ({r} after a retry), {s} stopped, {h} time-step halving(s). '
            'Cost {w:.0f} s in events (rebuild {rb:.0f} s, transfer {tr:.0f} s).').format(
            state=state, n=summ.events, a=summ.accepted, r=summ.retried, s=summ.stopped,
            ns='' if summ.events == 1 else 's', h=summ.dt_halvings, w=summ.wall_seconds, rb=summ.rebuild_seconds, tr=summ.transfer_seconds))
        if summ.stop is not None:
            e = summ.stop
            items = ''.join(f'<li><b>{label}</b> ({tab} tab): {advice}</li>' for label, tab, advice in e.settings)
            self._stopLabel.setText(f'<b>{e.title}</b><br>{e.reason}<br><br>{e.meaning}<br><br>'
                                    f'<b>Setting to change</b><ul>{items}</ul>{e.after}')
        elif summ.state == 'failed':
            self._stopLabel.setText(f'<b>The run failed</b> (not a named stop): {summ.message}')
        else:
            self._stopLabel.setText('')
        self._stopLabel.setVisible(bool(self._stopLabel.text()))
        self._bundleButton.setEnabled(bool(self._case) and (bool(rows) or bool(status)))
        self._table.setRowCount(len(rows))
        for i, r in enumerate(rows):
            cells = (r.event, r.time, r.result, r.trigger or '-', str(r.n_attempts), quality_text(r),
                     conservation_text(r), f'{r.wall_seconds:.1f} (rebuild {r.rebuild_seconds:.1f}, '
                                            f'transfer {r.transfer_seconds:.1f})')
            for j, text in enumerate(cells):
                it = QTableWidgetItem(text)
                it.setForeground(QColor(status_color(r.status)))
                it.setToolTip(self._rowTip(r))
                self._table.setItem(i, j, it)
        self._showSelected()

    @staticmethod
    def _rowTip(r) -> str:
        legend = {k: meaning for k, _w, meaning in event_timeline.STATUS_LEGEND}
        tip = f'{r.status_text}: {legend[r.status]}'
        if r.status == 'stopped':
            e = event_timeline.named_stops.explain(r.stop_reason, r.named_stop)
            if e is not None:
                tip += '\n' + e.short()
        return tip

    def _showSelected(self) -> None:
        sel = self._table.selectionModel().selectedRows() if self._table.selectionModel() else []
        if not sel or sel[0].row() >= len(self._rows):
            self._detail.setText(self.tr('Select an event to see its attempts and numbers.'))
            return
        r = self._rows[sel[0].row()]
        lines = [f'<b>{r.event}</b> at t = {r.time}: '
                 f'<span style="color:{status_color(r.status)}"><b>{r.status_text}</b></span>.']
        if r.above_target:
            lines.append('Above target: ' + ('; '.join(f for f in r.flags if f.startswith('above_target'))
                                              or 'a quality number is between the target and the fail line') + '.')
        if r.trigger:
            lines.append(f'Trigger: {r.trigger}.')
        lines.append(f'Attempts: {r.n_attempts}; time-step halvings {r.dt_halvings}; last strategy {r.strategy}.')
        for f in r.failures:
            lines.append(f'&nbsp;&nbsp;failed attempt: {f}')
        if r.remedies:
            lines.append('Remedies applied: ' + '; '.join(r.remedies))
        lines.append(f'Window {r.window_cells} cells, rebuilt {r.rebuilt_cells}, mesh after {r.cells_after or "-"}.')
        lines.append('Quality after: ' + quality_text(r) + '.')
        if r.coverage_min is not None or r.volume_mismatch is not None:
            lines.append(f'Transfer: coverage {_fmt(r.coverage_min, 6)}, volume mismatch {_fmt(r.volume_mismatch)}.')
        for q, rel in r.conservation:
            lines.append(f'&nbsp;&nbsp;conservation {q}: {rel:.3e}')
        lines.append(f'Cost: {r.wall_seconds:.1f} s (rebuild {r.rebuild_seconds:.1f}, transfer '
                     f'{r.transfer_seconds:.1f}).')
        if r.stop_reason:
            lines.append(f'<b>Stop:</b> {r.stop_reason}')
            e = event_timeline.named_stops.explain(r.stop_reason, r.named_stop) if r.named_stop else None
            if e is not None:
                lines.append('<b>Setting to change:</b> ' + '; '.join(f'{a} ({b} tab)' for a, b, _c in e.settings[:2]))
        self._detail.setText('<br>'.join(lines))

    # -- diagnostics ----------------------------------------------------------
    def saveBundle(self) -> str:
        """Write the diagnostics bundle (default place: the case's remesh folder) and offer it for saving elsewhere."""
        if not self._case:
            return ''
        from foamflow.services.dynamic_mesh.remesh import diagnostics
        try:
            path = diagnostics.write_bundle(self._case)
        except Exception as ex:
            logger.exception('Diagnostics bundle failed')
            QMessageBox.warning(self, self.tr('Diagnostics bundle'), str(ex))
            return ''
        self.bundleWritten.emit(path)
        return path

    def askBundleDestination(self) -> str:
        """Ask where to save the diagnostics bundle, before anything is written; '' when cancelled (D-MISC 1)."""
        if not self._case:
            return ''
        dest, _ = QFileDialog.getSaveFileName(self, self.tr('Save diagnostics bundle'),
                                              default_bundle_name(self._case), 'Zip (*.zip)')
        return dest or ''

    def saveBundleAs(self) -> str:
        """Save diagnostics bundle...: ask the destination first (Cancel writes nothing), then write the bundle
        into the case's remesh folder and copy it to the chosen file."""
        dest = self.askBundleDestination()
        if not dest:
            return ''
        path = self.saveBundle()
        if not path:
            return ''
        import shutil
        shutil.copyfile(path, dest)
        return dest


# ---------------------------------------------------------------------------
# App API (S6-unlisted part 2b-2): Refresh and Save diagnostics bundle... run
# workspace.remesh_timeline.refresh / .bundle.save when this panel is the one
# of the live Results workspace page (else the old bodies: a panel built on
# its own). The bundle's save dialog stays the window's: it asks the
# destination first (Cancel writes nothing), then the operation writes the
# bundle and copies it there (path).
def _timelineCommands(panel) -> bool:
    from foamflow.commands.shell import host
    provider = host.attached('workspace')
    page = getattr(provider, '_page', None)
    return getattr(getattr(page, '_propertyHost', None), '_remeshTimeline', None) is panel


def _runTimeline(panel, op, params, title=None):
    from foamflow.commands import execute
    res = execute(op, params)
    if res['ok']:
        return res['result']
    logger.warning('remesh timeline: %s refused: %s', op, res['error'])
    if title is not None:
        QMessageBox.warning(panel, title, res['error'].get('message', ''))
    return None


_SaveBundleAsLocal = RemeshTimelinePanel.saveBundleAs


def _saveBundleAsCommand(self) -> str:
    if not _timelineCommands(self):
        return _SaveBundleAsLocal(self)
    dest = self.askBundleDestination()      # asked first: Cancel writes nothing (D-MISC 1)
    if not dest:
        return ''
    result = _runTimeline(self, 'workspace.remesh_timeline.bundle.save', {'path': dest},
                          self.tr('Diagnostics bundle'))
    return result['path'] if result else ''


_saveBundleAsCommand.__name__ = 'saveBundleAs'
_saveBundleAsCommand.__qualname__ = 'RemeshTimelinePanel.saveBundleAs'
_saveBundleAsCommand.__wrapped__ = _SaveBundleAsLocal
RemeshTimelinePanel.saveBundleAsLocal = _SaveBundleAsLocal
RemeshTimelinePanel.saveBundleAs = _saveBundleAsCommand


def _refreshClicked(panel) -> None:
    if not _timelineCommands(panel):
        panel.reload(force=True)
        return
    _runTimeline(panel, 'workspace.remesh_timeline.refresh', {})


_RemeshTimelinePanelInitNoCommands = RemeshTimelinePanel.__init__


def _remeshTimelinePanelInit(self, parent=None):
    _RemeshTimelinePanelInitNoCommands(self, parent)
    self._refreshButton.clicked.disconnect()      # its one lambda: reload(force=True)
    self._refreshButton.clicked.connect(lambda *_a: _refreshClicked(self))


_remeshTimelinePanelInit.__name__ = '__init__'
_remeshTimelinePanelInit.__qualname__ = 'RemeshTimelinePanel.__init__'
_remeshTimelinePanelInit.__wrapped__ = _RemeshTimelinePanelInitNoCommands
RemeshTimelinePanel.__init__ = _remeshTimelinePanelInit
