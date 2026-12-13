"""Event timeline of a moving-body remesh run: the rows the Results tab shows (WP8.4).

Reads ``remesh/events.jsonl`` (and the rotated ``events.N.jsonl``, oldest first) as the driver wrote it
(``RemeshDriver.event_record``) and turns each record into a flat ``EventRow``; ``summarise`` totals the run and
attaches the explanation of a named stop (``named_stops``). No Qt, no OpenFOAM: a pure reader that survives a half
written last line and unknown keys.
"""
from __future__ import annotations

import glob
import json
import os
import re
from dataclasses import dataclass, field
from typing import Optional

from foamflow.services.dynamic_mesh.remesh import named_stops

#: quality numbers shown in the table, key in ``quality_after`` -> (column label, limit key in the thresholds or None)
QUALITY_KEYS = (('max_non_orthogonality', 'non-orth'), ('max_skewness', 'skew'),
                ('max_aspect_ratio', 'aspect'), ('min_volume', 'min vol'))


#: status of an event -> (word, plain meaning). The Results tab colours each by status (theme tokens) and shows this legend.
STATUS_LEGEND = (
    ('accepted', 'Accepted', 'The rebuilt mesh passed every check at or below the quality target.'),
    ('above_target', 'Accepted, above target',
     'Accepted, but a quality number is between the target and the fail line (the Acceptance tab).'),
    ('rejected', 'Rejected', 'No candidate mesh passed; the event was undone.'),
    ('stopped', 'Stopped', 'The run ended here on a named stop; the case is at the last accepted event.'),
)
STATUS_TEXT = {k: word for k, word, _m in STATUS_LEGEND}


@dataclass
class EventRow:
    event: str
    time: str
    accepted: bool
    trigger: str = ''
    n_attempts: int = 0
    dt_halvings: int = 0
    strategy: int = 0                       # of the last attempt
    failures: list = field(default_factory=list)   # failure class + detail of every failed attempt
    quality: dict = field(default_factory=dict)    # quality_after (numbers only)
    mesh_ok: Optional[bool] = None
    conservation: list = field(default_factory=list)   # [(quantity, relative)]
    conservation_worst: float = 0.0
    volume_mismatch: Optional[float] = None
    coverage_min: Optional[float] = None
    window_cells: int = 0
    rebuilt_cells: int = 0
    cells_after: int = 0
    wall_seconds: float = 0.0
    rebuild_seconds: float = 0.0
    transfer_seconds: float = 0.0
    stop_reason: str = ''
    named_stop: str = ''
    remedies: list = field(default_factory=list)
    restored: bool = False
    above_target: bool = False              # accepted, with a quality number between the target and the fail line
    flags: list = field(default_factory=list)

    @property
    def status(self) -> str:
        if self.accepted:
            return 'above_target' if self.above_target else 'accepted'
        return 'stopped' if self.named_stop else 'rejected'

    @property
    def status_text(self) -> str:
        return STATUS_TEXT[self.status] + (f' (attempt {self.n_attempts})' if self.accepted and self.n_attempts > 1
                                           else f' ({self.named_stop})' if self.status == 'stopped' else '')

    @property
    def result(self) -> str:
        if self.accepted:
            text = 'accepted' if self.n_attempts <= 1 else f'accepted (attempt {self.n_attempts})'
            return text + (', above target' if self.above_target else '')
        return f'stopped ({self.named_stop})' if self.named_stop else 'rejected'


@dataclass
class TimelineSummary:
    state: str = ''
    events: int = 0
    accepted: int = 0
    retried: int = 0                 # accepted after more than one attempt
    stopped: int = 0
    dt_halvings: int = 0
    wall_seconds: float = 0.0
    rebuild_seconds: float = 0.0
    transfer_seconds: float = 0.0
    time: str = ''
    message: str = ''
    stop: Optional[named_stops.StopExplanation] = None


def _files(case_dir) -> list:
    d = os.path.join(str(case_dir), 'remesh')
    rotated = []
    for p in glob.glob(os.path.join(d, 'events.*.jsonl')):
        m = re.fullmatch(r'events\.(\d+)\.jsonl', os.path.basename(p))
        if m:
            rotated.append((int(m.group(1)), p))
    # events.1.jsonl is the newest rotated file: oldest first means the highest number first
    out = [p for _n, p in sorted(rotated, reverse=True)]
    live = os.path.join(d, 'events.jsonl')
    if os.path.isfile(live):
        out.append(live)
    return out


def events_mtime(case_dir) -> float:
    """A cheap change marker (size + mtime of the live file) for a view that polls."""
    p = os.path.join(str(case_dir), 'remesh', 'events.jsonl')
    try:
        st = os.stat(p)
        return st.st_mtime + st.st_size
    except OSError:
        return 0.0


def read_records(case_dir) -> list:
    out = []
    for p in _files(case_dir):
        try:
            with open(p, encoding='utf-8', errors='replace') as fh:
                for line in fh:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        rec = json.loads(line)
                    except ValueError:
                        continue                       # a half written last line
                    if isinstance(rec, dict):
                        out.append(rec)
        except OSError:
            continue
    return out


def _num(v) -> Optional[float]:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if f == f and abs(f) != float('inf') else None


def row_of(rec: dict) -> EventRow:
    attempts = [a for a in (rec.get('attempts') or []) if isinstance(a, dict)]
    q = {k: _num(v) for k, v in (rec.get('quality_after') or {}).items() if k != 'mesh_ok'}
    cons = []
    for d in rec.get('conservation') or []:
        if isinstance(d, dict) and _num(d.get('relative')) is not None:
            cons.append((str(d.get('quantity', '')), float(d['relative'])))
    asm = rec.get('assembly') if isinstance(rec.get('assembly'), dict) else {}
    failures = [f"{a.get('failure')}: {a.get('detail', '')}".strip(': ') for a in attempts if a.get('failure')]
    reason = str(rec.get('stop_reason') or '')
    return EventRow(
        event=str(rec.get('event', '')), time=str(rec.get('time', '')), accepted=bool(rec.get('accepted')),
        trigger='; '.join(str(t) for t in (rec.get('trigger') or [])),
        n_attempts=len(attempts), dt_halvings=int(rec.get('dt_halvings') or 0),
        strategy=int(attempts[-1].get('strategy') or 0) if attempts else 0, failures=failures,
        quality={k: v for k, v in q.items() if v is not None},
        mesh_ok=(rec.get('quality_after') or {}).get('mesh_ok'),
        conservation=cons, conservation_worst=max((abs(r) for _q, r in cons), default=0.0),
        volume_mismatch=_num(asm.get('volume_mismatch')), coverage_min=_num(asm.get('coverage_min')),
        window_cells=int(rec.get('window_cells') or 0), rebuilt_cells=int(asm.get('rebuilt_cells') or 0),
        cells_after=int(asm.get('cells_after') or asm.get('merged_cells') or 0),
        wall_seconds=_num(rec.get('wall_seconds')) or 0.0, rebuild_seconds=_num(rec.get('rebuild_seconds')) or 0.0,
        transfer_seconds=_num(rec.get('transfer_seconds')) or 0.0,
        stop_reason=reason, named_stop=str(rec.get('named_stop') or named_stops_kind(reason)),
        remedies=[str(r) for r in (rec.get('remedies') or [])], restored=bool(rec.get('restored')),
        above_target=bool(rec.get('above_target')) or any(str(f).startswith('above_target') for f in rec.get('flags') or []),
        flags=[str(f) for f in (rec.get('flags') or [])])


def named_stops_kind(reason: str) -> str:
    from foamflow.services.dynamic_mesh.remesh.driver import named_stop_kind
    return named_stop_kind(reason)


def load(case_dir) -> list:
    """All event rows of the case, in order."""
    return [row_of(r) for r in read_records(case_dir)]


def summarise(rows: list, status: Optional[dict] = None) -> TimelineSummary:
    status = status or {}
    s = TimelineSummary(state=str(status.get('state') or ''), time=str(status.get('time') or ''),
                        message=str(status.get('message') or ''))
    for r in rows:
        s.events += 1
        s.accepted += r.accepted
        s.retried += bool(r.accepted and r.n_attempts > 1)
        s.stopped += (not r.accepted)
        s.dt_halvings += r.dt_halvings
        s.wall_seconds += r.wall_seconds
        s.rebuild_seconds += r.rebuild_seconds
        s.transfer_seconds += r.transfer_seconds
    s.stop = named_stops.explain_status(status)
    if s.stop is None and rows and not rows[-1].accepted and rows[-1].named_stop:
        s.stop = named_stops.explain(rows[-1].stop_reason, rows[-1].named_stop)
    return s


def read_status(case_dir) -> dict:
    from foamflow.services.dynamic_mesh.remesh import run_controller as rc
    try:
        return rc.read_status(str(case_dir)) or {}
    except Exception:
        return {}


def has_run(case_dir) -> bool:
    d = os.path.join(str(case_dir), 'remesh')
    return os.path.isfile(os.path.join(d, 'events.jsonl')) or os.path.isfile(os.path.join(d, 'RUN_STATUS.json'))
