"""Remesh event driver: run the solver in chunks, fire an event, resume.

How the trigger gets metrics from the solver
--------------------------------------------
OpenFOAM v13 ships no mesh-quality function object (src/functionObjects has
only field/forces/solvers/utilities; utilities has ``checkMesh``,
``stopAt``, ``setWriteInterval``, ``systemCall``, ``codedFunctionObject``).
We avoid ``coded`` code and keep the WSL part minimal with a chunked loop:

1. ``SolverRunner.run_chunk`` advances the solver a fixed number of time
   steps (the real runner sets ``endTime`` to ``t + n * deltaT`` and
   ``writeInterval`` so the last step is written, then calls ``foamRun``).
2. It runs ``checkMesh -latestTime -allGeometry -allTopology`` on the written
   time and parses the output with :func:`parse_checkmesh_output`
   (non-orthogonality, skewness, aspect ratio, minimum volume, mesh OK).
3. Metrics only Python can compute (cell volume ratio against zone
   construction, look-ahead negative volume from the predicted body motion,
   distance of the body to the window edge) come from the optional
   ``metrics_hook(case_dir, time_name, metrics) -> dict`` and are merged in.
4. :func:`evaluate_trigger` is a pure function over the merged metrics dict.

The chunk length is the "every n steps" of the plan; the cost is one
checkMesh per chunk, which is small against the solver chunk.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import time
from dataclasses import dataclass, field
from typing import Callable, Optional, Protocol

from foamflow.services.dynamic_mesh.remesh.recovery import (
    COMMITTED_RECEIPT, EventContext, EventOutcome, RecoveryController, _cp_root, committed_events,
    next_event_name, recover_interrupted, remesh_root, rollback_accepted,
)
from foamflow.services.dynamic_mesh.remesh import storage as _storage
from foamflow.services.dynamic_mesh.remesh import window_rules as _window_rules
from foamflow.services.dynamic_mesh.remesh.time_archive import archive_old_times, restore_archived_times


# --------------------------------------------------------------------------
# Trigger (pure)
# --------------------------------------------------------------------------

@dataclass
class TriggerThresholds:
    max_non_orthogonality: float = 60.0
    max_skewness: float = 2.0
    max_volume_ratio: float = 10.0          # cell volume / volume at zone construction (or inverse)
    lookahead_min_volume: float = 0.0       # fire if predicted min volume <= this
    window_edge_distance_cells: float = 2.0  # fire when the body is this close to the window edge
    max_morph_strain: float = 0.0           # WP2.10: fire when the next step's predicted morph strain exceeds this (0 = off)

    def tightened(self, factor: float) -> 'TriggerThresholds':
        return TriggerThresholds(
            self.max_non_orthogonality * factor, self.max_skewness * factor,
            max(1.0, self.max_volume_ratio * factor), self.lookahead_min_volume,
            self.window_edge_distance_cells / factor, self.max_morph_strain)


@dataclass
class TriggerDecision:
    fire: bool
    reasons: list = field(default_factory=list)


def evaluate_trigger(metrics: dict, th: TriggerThresholds) -> TriggerDecision:
    """Decide from solver-side metrics. Missing keys are not evaluated.

    Keys: max_non_orthogonality, max_skewness, max_volume_ratio (>= 1, symmetric
    growth/shrink), lookahead_volume_ratio (the same, predicted at the next check), lookahead_min_volume,
    window_edge_distance_cells.
    """
    why = []
    v = metrics.get('max_non_orthogonality')
    if v is not None and v > th.max_non_orthogonality:
        why.append(f'non-orthogonality {v:.1f} > {th.max_non_orthogonality:g}')
    v = metrics.get('max_skewness')
    if v is not None and v > th.max_skewness:
        why.append(f'skewness {v:.2f} > {th.max_skewness:g}')
    v = metrics.get('max_volume_ratio')
    if v is not None and v > th.max_volume_ratio:
        why.append(f'volume ratio {v:.2f} > {th.max_volume_ratio:g}')
    v = metrics.get('lookahead_volume_ratio')
    if v is not None and v > th.max_volume_ratio:
        why.append(f'look-ahead volume ratio {v:.2f} > {th.max_volume_ratio:g}')
    v = metrics.get('lookahead_min_volume')
    if v is not None and v <= th.lookahead_min_volume:
        why.append(f'look-ahead volume {v:g} <= {th.lookahead_min_volume:g}')
    v = metrics.get('predicted_morph_strain')
    if v is not None and th.max_morph_strain > 0.0 and v > th.max_morph_strain:
        why.append(f'predicted morph strain {v:.2f} > {th.max_morph_strain:g}')
    v = metrics.get('window_edge_distance_cells')
    if v is not None and v < th.window_edge_distance_cells:
        why.append(f'window edge {v:.1f} cells < {th.window_edge_distance_cells:g}')
    if metrics.get('mesh_ok') is False and not why:
        why.append('checkMesh reports failed checks')
    return TriggerDecision(bool(why), why)


def make_trigger(th: TriggerThresholds) -> Callable[[dict], TriggerDecision]:
    return lambda metrics: evaluate_trigger(metrics, th)


_NUM = r'([-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?)'


def parse_checkmesh_output(text: str) -> dict:
    """Parse OpenFOAM v13 checkMesh output into a metrics dict."""
    m: dict = {}
    pats = {
        'max_aspect_ratio': r'Max aspect ratio\s*=\s*' + _NUM,
        'max_skewness': r'Max skewness\s*=\s*' + _NUM,
        'max_non_orthogonality': r'non-orthogonality\s+Max:\s*' + _NUM,
        'min_volume': r'Min volume\s*=\s*' + _NUM,
    }
    for key, pat in pats.items():
        found = re.findall(pat, text)
        if found:
            m[key] = float(found[-1])
    if re.search(r'Mesh OK', text):
        m['mesh_ok'] = True
    elif re.search(r'Failed\s+\d+\s+mesh checks', text) or '***' in text:
        m['mesh_ok'] = False
    return m


def parse_checkmesh_steps(log_text: str) -> dict:
    """Worst metrics over the steps of a solver log that runs the checkMesh function object; {} without it."""
    per = [parse_checkmesh_output(b) for b in re.split(r'(?m)^Time = ', log_text)[1:]]
    per = [m for m in per if 'max_skewness' in m or 'max_non_orthogonality' in m]
    if not per:
        return {}
    out: dict = {'mesh_checks': len(per), 'mesh_ok': all(m.get('mesh_ok', True) for m in per)}
    for key in ('max_aspect_ratio', 'max_skewness', 'max_non_orthogonality'):
        vals = [m[key] for m in per if key in m]
        if vals:
            out[key] = max(vals)
    vols = [m['min_volume'] for m in per if 'min_volume' in m]
    if vols:
        out['min_volume'] = min(vols)
    return out


_BODY_ACC = re.compile(r'(?m)^\s*(?:Linear|Angular) acceleration: \(' + _NUM + r' ' + _NUM + r' ' + _NUM + r'\)')
COUPLING_STEPS = 4          # consecutive diverging steps that flag a chunk
COUPLING_GROWTH = 4.0       # and the growth of the last iterate change over them


def coupling_divergence(log_text: str, steps: int = COUPLING_STEPS, growth: float = COUPLING_GROWTH) -> str:
    """'' or why the fluid-body outer iteration of a rigidBodyMotion run is diverging (open item 14).

    Per time step the body accelerations reported by the outer iterations (linear and angular, every body) form
    one vector per iteration. A step diverges when its last change is larger than the change before it and
    points the other way (the added-mass divergence: sign flip, growing). The chunk is flagged when the last
    ``steps`` steps with three or more iterations all diverge and the last change grew by more than ``growth``
    over them. A light body can swing inside each step without growing from step to step (a thin morph band at
    a stable time step); that is not flagged. Logs without three iterations per step are never flagged.
    """
    seen = []
    for block in re.split(r'(?m)^Time = ', log_text)[1:]:
        its = []
        for it in re.split(r'(?m)^PIMPLE: Iteration ', block)[1:]:
            v = [float(x) for m in _BODY_ACC.finditer(it) for x in m.groups()]
            if v:
                its.append(v)
        if len(its) < 3 or len(its[-1]) != len(its[-2]) or len(its[-2]) != len(its[-3]):
            continue
        d1 = [b - a for a, b in zip(its[-3], its[-2])]
        d2 = [b - a for a, b in zip(its[-2], its[-1])]
        n1 = sum(x * x for x in d1) ** 0.5
        n2 = sum(x * x for x in d2) ** 0.5
        seen.append((n2 > n1 > 0.0 and sum(a * b for a, b in zip(d1, d2)) < 0.0, n2))
    if len(seen) < steps:
        return ''
    tail = seen[-steps:]
    if all(div for div, _ in tail) and tail[-1][1] > growth * tail[0][1]:
        return (f'the body acceleration of the outer iterations alternates and grows in the last {steps} steps '
                f'(last change {tail[0][1]:.3g} -> {tail[-1][1]:.3g})')
    return ''


# --------------------------------------------------------------------------
# Runner protocol
# --------------------------------------------------------------------------

@dataclass
class ChunkResult:
    ok: bool
    time_name: str
    finished: bool = False                  # endTime reached
    metrics: dict = field(default_factory=dict)
    message: str = ''


class SolverRunner(Protocol):
    def run_chunk(self, case_dir: str, n_steps: int) -> ChunkResult: ...

    def halve_dt(self, case_dir: str) -> None: ...


# --------------------------------------------------------------------------
# Driver
# --------------------------------------------------------------------------

@dataclass
class DriverResult:
    finished: bool
    events: list = field(default_factory=list)      # list[EventOutcome]
    stop_reason: str = ''
    time_name: str = ''
    recovered: str = ''
    rollbacks: int = 0                              # accepted events undone because the solver crashed after them
    named_stop: str = ''                            # 'contact' | 'boundary' | 'budget' | 'disk' | 'drift' when stop_reason is a named stop


NAMED_STOPS = ('contact', 'boundary', 'budget', 'disk', 'drift')


def named_stop_kind(reason: str) -> str:
    """'contact', 'boundary' or 'disk' when ``reason`` is a named stop (``contact: ...`` / ``disk: ...``), else ''."""
    for k in NAMED_STOPS:
        if (reason or '').startswith(k + ':'):
            return k
    return ''


class RemeshDriver:
    def __init__(self, case_dir: str, steps, controller: RecoveryController,
                 trigger: Callable[[dict], TriggerDecision], solver_runner: SolverRunner, *,
                 backend=None, make_context: Optional[Callable[..., EventContext]] = None,
                 metrics_hook: Optional[Callable[[str, str, dict], dict]] = None,
                 chunk_steps: int = 20, max_events: int = 1000,
                 min_chunks_between_events: int = 1,
                 tighten_per_halving: float = 0.8,
                 thresholds: Optional[TriggerThresholds] = None,
                 context_kwargs: Optional[dict] = None,
                 post_accept_chunks: int = 3, max_log_bytes: int = 8 << 20, log_keep: int = 4,
                 archive_old_times: bool = False, keep_times: int = 3,
                 archive_mode: str = 'rename', archive_dir: str = '', disk_budget_gb: float = 0.0,
                 disk_free_floor_gb: float = 0.0, checkpoint_keep: int = 2,
                 compress_old_checkpoints: bool = False, disk_usage_fn: Optional[Callable] = None):
        self.case_dir = case_dir
        self.steps = steps
        self.controller = controller
        self.trigger = trigger
        self.runner = solver_runner
        self.backend = backend
        self.make_context = make_context
        self.metrics_hook = metrics_hook
        self.chunk_steps = chunk_steps
        self.event_gate = None                     # twofold: callable(case_dir, chunk_steps, time_name) -> ('skip'|'stop'|'', why)
        self.chunk_planner = None                  # WP2.10: callable(case_dir, chunk_steps) -> steps of the next chunk
        self.morph = None                          # WP2.10: morph.MorphSettings (band report strain limit)
        self.max_events = max_events
        self.min_chunks = min_chunks_between_events
        self.tighten = tighten_per_halving
        self.thresholds = thresholds
        self.context_kwargs = dict(context_kwargs or {})
        self.post_accept_chunks = post_accept_chunks      # a solver crash this soon after an event undoes the event
        self.max_log_bytes = max_log_bytes                # events.jsonl rotates at this size, `log_keep` old files kept
        self.log_keep = log_keep
        # run cost (R1): after an accepted chunk, move old time directories to <case>/remesh/archive/<time>
        self.archive_old_times = archive_old_times
        self.keep_times = keep_times
        # storage (WP5.1): what archiving does with old times, the disk budget and floor, checkpoint retention
        self.archive_mode = archive_mode
        self.archive_dir = archive_dir
        self.disk_budget_gb = disk_budget_gb
        self.disk_free_floor_gb = disk_free_floor_gb
        self.checkpoint_keep = checkpoint_keep
        self.compress_old_checkpoints = compress_old_checkpoints
        self.disk_usage_fn = disk_usage_fn                # tests inject a fake shutil.disk_usage
        self.start_time = ''

    def storage_config(self) -> '_storage.StorageConfig':
        return _storage.StorageConfig(
            archive_mode=self.archive_mode, archive_dir=self.archive_dir, disk_budget_gb=float(self.disk_budget_gb),
            disk_free_floor_gb=float(self.disk_free_floor_gb), checkpoint_keep=int(self.checkpoint_keep),
            compress_old_checkpoints=bool(self.compress_old_checkpoints))

    def _disk_stop(self, kind: str) -> str:
        """'' when the coming ``kind`` ('chunk' | 'event') fits the disk budget and floor, else the ``disk: ...`` reason.
        On a breach the relief steps run first (archive old times, prune and pack checkpoints) and the check is
        repeated, so the stop comes only when freeing space was not enough."""
        cfg = self.storage_config()
        if not cfg.limits_disk:
            return ''
        st = _storage.check_disk(self.case_dir, cfg, kind, usage_fn=self.disk_usage_fn)
        if st.ok:
            return ''
        self._relieve(cfg)
        st = _storage.check_disk(self.case_dir, cfg, kind, usage_fn=self.disk_usage_fn)
        if st.ok:
            return ''
        self._log({'disk_stop': kind, 'reason': st.reason[:400], 'used_bytes': st.used, 'free_bytes': st.free,
                   'need_bytes': st.need})
        return st.reason

    def _adapt_dt(self, outcome: EventOutcome) -> None:
        """WP1.7 (``dtAfterEvent courant``): scale the step to the Courant limit of the rebuilt cells (dt_adapt.py)."""
        plan = getattr(self.steps, '_dt_plan', None)
        if plan is None or not outcome.accepted or not 0.0 < plan.factor < 1.0:
            return
        from foamflow.services.dynamic_mesh.remesh import dt_adapt
        new_dt = dt_adapt.apply_dt_factor(self.case_dir, plan.factor, self._time_dirs()[-1][1] if self._time_dirs() else None)
        self._log({'dt_event': outcome.event, 'dt_after_event': new_dt, **plan.as_record()})
        self.steps._dt_plan = None

    def _after_accept(self) -> None:
        """Checkpoints beyond the kept number are pruned and, if asked, the older ones packed after every accepted
        event, whether or not a disk limit is set."""
        cfg = self.storage_config()
        if cfg.checkpoint_keep >= 2 and not cfg.compress_old_checkpoints:
            return
        try:
            if cfg.checkpoint_keep < 2:
                _storage.prune_to(self.case_dir, cfg.checkpoint_keep)
            if cfg.compress_old_checkpoints:
                _storage.compress_old_checkpoints(self.case_dir)
        except OSError as exc:
            self._log({'storage_relief_failed': str(exc)[:300]})

    def _relieve(self, cfg) -> None:
        self._archive()
        try:
            gone = _storage.prune_to(self.case_dir, cfg.checkpoint_keep)
            packed = _storage.compress_old_checkpoints(self.case_dir) if cfg.compress_old_checkpoints else []
        except OSError as exc:
            self._log({'storage_relief_failed': str(exc)[:300]})
            return
        if gone or packed:
            self._log({'storage_relief': {'checkpoints_removed': gone, 'checkpoints_packed': packed}})

    def _archive(self) -> None:
        if not self.archive_old_times:
            return
        try:
            moved = archive_old_times(self.case_dir, self.keep_times, self.start_time or None,
                                      mode=self.archive_mode, archive_dir=self.archive_dir)
        except (OSError, ValueError) as exc:                  # a failed archive costs speed, never the run
            self._log({'archive_failed': str(exc)[:300]})
            return
        if moved:
            self._log({'archived_times': moved})

    @property
    def log_path(self) -> str:
        return os.path.join(remesh_root(self.case_dir), 'events.jsonl')

    def _log(self, record: dict) -> None:
        os.makedirs(remesh_root(self.case_dir), exist_ok=True)
        if self.max_log_bytes and os.path.isfile(self.log_path) and \
                os.path.getsize(self.log_path) >= self.max_log_bytes:
            self._rotate_log()
        with open(self.log_path, 'a', encoding='utf-8') as fh:
            fh.write(json.dumps(record, sort_keys=True) + '\n')
            fh.flush()
            os.fsync(fh.fileno())

    def _rotate_log(self) -> None:
        """events.jsonl -> events.1.jsonl -> ... ; the oldest beyond ``log_keep`` is dropped."""
        base = os.path.join(remesh_root(self.case_dir), 'events')
        for i in range(self.log_keep, 0, -1):
            src = self.log_path if i == 1 else f'{base}.{i - 1}.jsonl'
            dst = f'{base}.{i}.jsonl'
            if os.path.isfile(src):
                os.replace(src, dst)

    def logged_events(self) -> dict:
        """{event: last record} over the current and rotated logs (for the consistency checks)."""
        base = os.path.join(remesh_root(self.case_dir), 'events')
        out: dict = {}
        files = [f'{base}.{i}.jsonl' for i in range(self.log_keep, 0, -1)] + [self.log_path]
        for f in files:
            if not os.path.isfile(f):
                continue
            with open(f, encoding='utf-8') as fh:
                for line in fh:
                    try:
                        r = json.loads(line)
                    except ValueError:
                        continue
                    if r.get('event'):
                        out[r['event']] = r
        return out

    def reconcile_log(self) -> list:
        """An accept that finished but was not logged (the process died between them) gets its record now.

        Returns the events added. Every committed checkpoint without a record is such an event.
        """
        known = self.logged_events()
        added = []
        for ev in committed_events(self.case_dir):
            if ev in known:
                continue
            try:
                with open(os.path.join(_cp_root(self.case_dir), ev, COMMITTED_RECEIPT), encoding='utf-8') as fh:
                    t = json.load(fh).get('time_name', '')
            except (OSError, ValueError):
                t = ''
            self._log({'event': ev, 'time': t, 'accepted': True, 'recovered_record': True,
                       'note': 'accepted before the process stopped; record written at restart'})
            added.append(ev)
        return added

    def _context(self, time_name: str) -> EventContext:
        if self.make_context is not None:
            return self.make_context(self.case_dir, time_name, self.steps, self.backend)
        kw = dict(self.context_kwargs)
        kw.setdefault('keep_checkpoints', self.checkpoint_keep)
        return EventContext(case_dir=self.case_dir, time_name=time_name,
                            backend=self.backend, steps=self.steps,
                            halve_dt=lambda n: self.runner.halve_dt(self.case_dir),
                            **kw)

    drift_limit_percent = 0.0         # Acceptance: cap on the summed volume mismatch of the accepted events; 0 = off

    def _drift_stop(self, outcome: EventOutcome) -> str:
        """Add the accepted event to the cumulative drift ledger; the ``drift:`` reason when the cap is exceeded."""
        if self.drift_limit_percent <= 0.0:
            return ''
        from foamflow.services.dynamic_mesh.remesh.acceptance import DriftLedger
        if getattr(self, '_drift_ledger', None) is None:
            self._drift_ledger = DriftLedger(self.case_dir, self.drift_limit_percent)
        la = getattr(self.steps, 'last_assembly', None) or {}
        return self._drift_ledger.add(outcome.event, la.get('volume_mismatch'), la.get('window_volume_share')) or ''

    def event_record(self, outcome: EventOutcome, decision: TriggerDecision, before: dict,
                     time_name: str, wall: float) -> dict:
        rec = {
            'event': outcome.event, 'time': time_name, 'accepted': outcome.accepted,
            'trigger': [t[:160] for t in decision.reasons[:4]],
            'window_cells': outcome.window_cells,
            'rebuild_seconds': round(outcome.rebuild_seconds, 4),
            'transfer_seconds': round(outcome.transfer_seconds, 4),
            'wall_seconds': round(wall, 4),
            'conservation': [{'quantity': d.quantity, 'relative': d.relative}
                             for d in outcome.conservation],
            'quality_before': before, 'quality_after': outcome.quality_after,
            'attempts': [{'attempt': a.attempt, 'window_cells': a.window_cells,
                          'strategy': a.strategy, 'dt_halvings': a.dt_halvings,
                          'accepted': a.accepted,
                          'failure': a.failure.value if a.failure else None,
                          'detail': (a.detail or '')[:240], 'seconds': round(a.seconds, 4)}
                         for a in outcome.attempts[:12]],
            'remedies': outcome.remedies[:12], 'dt_halvings': outcome.dt_halvings,
            'stop_reason': (outcome.stop_reason or '')[:400], 'missing': outcome.missing[:12],
            'restored': outcome.restored,
        }
        if outcome.flags:
            rec['flags'] = list(outcome.flags)[:8]
            if any(f.startswith('above_target') for f in outcome.flags):
                rec['above_target'] = True
        kind = named_stop_kind(outcome.stop_reason)
        if kind:
            rec['named_stop'] = kind
        zp = getattr(self.steps, 'last_zone_parameters_used', None)
        if isinstance(zp, dict) and zp:
            rec['zone_parameters_used'] = zp
        rec['morph_band'] = self.morph_band_record()
        # Phase 4 transfer facts of the (last) attempt: volume mismatch, coverage gate, old-time fields that
        # fell back to first order, written by RealRemeshSteps; other step implementations may leave it empty
        asm = getattr(self.steps, 'last_assembly', None)
        if isinstance(asm, dict) and asm:
            rec['assembly'] = {k: v for k, v in asm.items() if isinstance(v, (int, float, str, bool, list))}
        return rec

    def morph_band_record(self) -> dict:
        """WP2.10: the morph band of every body as the chunk that triggered the event ran with it (width, the strain
        the next chunk would add) and the warnings for a thin band. Empty when the dictionary cannot be read."""
        try:
            from foamflow.services.dynamic_mesh.remesh import morph
            limit = self.morph.max_strain if self.morph is not None else 0.75
            return morph.band_report(self.case_dir, chunk_steps=self.chunk_steps, max_strain=limit)
        except Exception:                                   # noqa: BLE001  a report must never stop a run
            return {}

    # -- helpers for the loop -------------------------------------------------
    def _time_dirs(self) -> list:
        out = []
        for n in os.listdir(self.case_dir):
            if os.path.isdir(os.path.join(self.case_dir, n)):
                try:
                    out.append((float(n), n))
                except ValueError:
                    pass
        return sorted(out)

    def _drop_times_after(self, t_good: float) -> list:
        """Delete the time directories a failed solver chunk may have left half written."""
        gone = []
        for t, n in self._time_dirs():
            if t > t_good + 1e-12:
                shutil.rmtree(os.path.join(self.case_dir, n), ignore_errors=True)
                gone.append(n)
        return gone

    def _undo_last_event(self, last: EventOutcome, res: 'DriverResult', why: str) -> None:
        """The solver could not run the mesh an accepted event made: undo the event, halve dt, remesh earlier."""
        if self.archive_old_times:
            restore_archived_times(self.case_dir)     # the retired mesh instances of earlier times belong to the rollback
        _storage.unpack_checkpoint(self.case_dir, last.event)     # a packed checkpoint is brought back first
        note = rollback_accepted(self.case_dir, last.event)
        _window_rules.unmark_event(self.case_dir, last.event)
        halvings = max(1, last.dt_halvings + 1)
        for _ in range(halvings):
            self.runner.halve_dt(self.case_dir)
        self._log({'event': last.event, 'accepted': False, 'rolled_back': True, 'reason': why[:400],
                   'note': note, 'dt_halvings_applied': halvings})
        res.rollbacks += 1
        if self.thresholds is not None:
            self.thresholds = self.thresholds.tightened(self.tighten ** halvings)
            self.trigger = make_trigger(self.thresholds)

    # -- the last chunk's metrics, so a restart can judge the trigger again ------------
    @property
    def chunk_state_path(self) -> str:
        return os.path.join(remesh_root(self.case_dir), 'LAST_CHUNK.json')

    def _write_chunk_state(self, time_name: str, metrics: dict, chunks_since: int) -> None:
        os.makedirs(remesh_root(self.case_dir), exist_ok=True)
        tmp = self.chunk_state_path + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as fh:
            json.dump({'time': time_name, 'metrics': metrics, 'chunks_since': chunks_since}, fh)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, self.chunk_state_path)

    def _resume_chunk_state(self) -> Optional[dict]:
        """The last chunk's metrics when the case is still at that time and no accepted event consumed them.

        A process killed after a chunk but before (or during) the event it triggered would otherwise run one more
        chunk first and see the trigger one chunk late; judging the stored metrics again makes the resumed run
        fire the same event at the same time as an uninterrupted run.
        """
        try:
            with open(self.chunk_state_path, encoding='utf-8') as fh:
                st = json.load(fh)
        except (OSError, ValueError):
            return None
        times = self._time_dirs()
        if not times or times[-1][1] != st.get('time'):
            return None
        accepted = {r.get('time') for r in self.logged_events().values() if r.get('accepted')}
        for ev in committed_events(self.case_dir):
            try:
                with open(os.path.join(_cp_root(self.case_dir), ev, COMMITTED_RECEIPT), encoding='utf-8') as fh:
                    accepted.add(json.load(fh).get('time_name'))
            except (OSError, ValueError):
                pass
        st['consumed'] = st['time'] in accepted
        return st

    def _probe_unrecorded_chunk(self) -> Optional[dict]:
        """A restart whose latest time is newer than the stored chunk: the process died after the solver wrote
        that time and before its metrics were stored. Ask the runner (if it can) for the metrics of what is on
        disk, so the trigger is judged on that state like an uninterrupted run would have."""
        probe = getattr(self.runner, 'probe', None)
        try:
            with open(self.chunk_state_path, encoding='utf-8') as fh:
                st = json.load(fh)
        except (OSError, ValueError):
            return None                                     # never ran under this driver: nothing was missed
        times = self._time_dirs()
        if probe is None or not times or _as_float(st.get('time'), 0.0) >= times[-1][0] - 1e-12:
            return None
        got = probe(self.case_dir)
        if not got.ok:
            return None
        metrics = dict(got.metrics)
        if self.metrics_hook is not None:
            metrics.update(self.metrics_hook(self.case_dir, got.time_name, metrics))
        out = {'time': got.time_name, 'metrics': metrics, 'chunks_since': int(st.get('chunks_since', 0)) + 1}
        accepted = {r.get('time') for r in self.logged_events().values() if r.get('accepted')}
        out['consumed'] = got.time_name in accepted
        return out

    def run(self) -> DriverResult:
        res = DriverResult(finished=False)
        res.recovered = recover_interrupted(self.case_dir) or ''
        added = self.reconcile_log()
        saved = self._resume_chunk_state() or self._probe_unrecorded_chunk()
        forced = saved if saved is not None and not saved['consumed'] else None
        if added:
            res.recovered = (res.recovered + '; ' if res.recovered else '') + f'logged {added}'
        chunks_since = int(saved.get('chunks_since', self.min_chunks)) if saved is not None else self.min_chunks
        last_accepted: Optional[EventOutcome] = None
        since_accept = 0
        rollbacks_left = getattr(self.controller.limits, 'max_dt_halvings', 3)
        relaxed = False                      # added-mass relaxation is tried once, before the step is halved
        t_good = self._time_dirs()[-1][0] if self._time_dirs() else 0.0
        if self._time_dirs():
            self.start_time = self._time_dirs()[-1][1]
        while True:
            if forced is not None:
                chunk = ChunkResult(True, forced['time'])
            else:
                why = self._disk_stop('chunk')
                if why:
                    res.named_stop, res.stop_reason = 'disk', why
                    return res
                n_steps = self.chunk_steps
                if self.chunk_planner is not None:
                    n_steps = max(1, min(int(self.chunk_planner(self.case_dir, self.chunk_steps)), self.chunk_steps))
                chunk = self.runner.run_chunk(self.case_dir, n_steps)
            res.time_name = chunk.time_name
            if not chunk.ok:
                if last_accepted is not None and since_accept <= self.post_accept_chunks and rollbacks_left > 0:
                    rollbacks_left -= 1
                    self._undo_last_event(last_accepted, res, f'solver failed after the event: {chunk.message}')
                    last_accepted, since_accept = None, 0
                    t_good = self._time_dirs()[-1][0] if self._time_dirs() else 0.0
                    chunks_since = self.min_chunks
                    continue
                if chunk.metrics.get('coupling_divergence') and rollbacks_left > 0:
                    # no event to undo: rerun the chunk from its start (relaxed once, then at half the step)
                    relax = None if relaxed else getattr(self.runner, 'relax_added_mass', None)
                    note = relax(self.case_dir) if relax is not None else ''
                    relaxed = True
                    if note:
                        gone = self._drop_times_after(t_good)
                        self._log({'chunk': chunk.time_name, 'coupling_divergence': True, 'reason': chunk.message[:400],
                                   'removed': gone, 'added_mass_relaxation': note})
                        res.rollbacks += 1
                        continue
                    rollbacks_left -= 1
                    gone = self._drop_times_after(t_good)
                    self.runner.halve_dt(self.case_dir)
                    self._log({'chunk': chunk.time_name, 'coupling_divergence': True, 'reason': chunk.message[:400],
                               'removed': gone, 'dt_halvings_applied': 1})
                    res.rollbacks += 1
                    continue
                gone = self._drop_times_after(t_good)
                res.stop_reason = f'solver failed: {chunk.message}' + \
                    (f' (removed unfinished time directories {gone})' if gone else '')
                return res
            t_good = max(t_good, _as_float(chunk.time_name, t_good))
            if chunk.finished:
                res.finished = True
                return res
            if forced is None:
                self._archive()
            since_accept += 1
            if forced is not None:
                metrics, forced = dict(forced.get('metrics') or {}), None
            else:
                metrics = dict(chunk.metrics)
                if self.metrics_hook is not None:
                    metrics.update(self.metrics_hook(self.case_dir, chunk.time_name, metrics))
                chunks_since += 1
                self._write_chunk_state(chunk.time_name, metrics, chunks_since)
            decision = self.trigger(metrics)
            if not decision.fire or chunks_since < self.min_chunks:
                continue
            if len(res.events) >= self.max_events:
                res.stop_reason = f'event limit {self.max_events} reached'
                return res
            why = self._disk_stop('event')
            if why:
                res.named_stop, res.stop_reason = 'disk', why
                return res
            if self.event_gate is not None:
                verdict, why = self.event_gate(self.case_dir, self.chunk_steps, chunk.time_name)
                if verdict == 'stop':
                    res.named_stop, res.stop_reason = 'contact', why
                    self._log({'event_gate': 'stop', 'time': chunk.time_name, 'reason': why[:400]})
                    return res
                if verdict == 'skip':                    # no window fits: keep morphing, the trigger is read again next chunk
                    self._log({'event_gate': 'skip', 'time': chunk.time_name, 'reason': why[:400]})
                    continue
            ctx = self._context(chunk.time_name)
            defer = getattr(self.steps, 'defer_event', None)
            why = defer(ctx, metrics) if defer is not None else ''
            if why:                                     # no window fits and the morph carries the next step: no event
                self._log({'chunk': chunk.time_name, 'deferred': True, 'reason': why[:400]})
                continue
            t0 = time.perf_counter()
            outcome = self.controller.run_event(ctx)
            if (not outcome.accepted and self.event_gate is not None
                    and (outcome.stop_reason or '').startswith('nowindow:')):
                verdict, why = self.event_gate(self.case_dir, self.chunk_steps, chunk.time_name, outcome.stop_reason)
                self._log({'event_gate': verdict or 'stop', 'time': chunk.time_name, 'reason': why[:400], 'refused': outcome.event})
                if verdict == 'skip':                    # the checkpoint is restored: morph on, the trigger is read again
                    continue
                res.named_stop, res.stop_reason = 'contact', why or outcome.stop_reason
                res.events.append(outcome)
                return res
            self._log(self.event_record(outcome, decision, metrics, chunk.time_name,
                                        time.perf_counter() - t0))
            res.events.append(outcome)
            chunks_since = 0
            self._write_chunk_state(chunk.time_name, metrics, 0)
            if not outcome.accepted:
                kind = named_stop_kind(outcome.stop_reason)
                if kind:
                    # the case stays at the last accepted state (the controller restored the checkpoint)
                    res.named_stop = kind
                    res.stop_reason = outcome.stop_reason
                else:
                    res.stop_reason = f'event {outcome.event} stopped: {outcome.stop_reason}'
                return res
            last_accepted, since_accept = outcome, 0
            self._after_accept()
            drift = self._drift_stop(outcome)
            if drift:                                   # the event is accepted and kept; the run ends here, named
                res.named_stop, res.stop_reason = 'drift', drift
                self._log({'drift_stop': outcome.event, 'reason': drift[:400]})
                return res
            _window_rules.mark_event(self.case_dir, outcome.event, chunk.time_name)     # WP4.5 history ledger
            self._adapt_dt(outcome)
            if outcome.dt_halvings and self.thresholds is not None:
                # "remesh earlier": tighten the trigger after a dt reduction
                self.thresholds = self.thresholds.tightened(self.tighten ** outcome.dt_halvings)
                self.trigger = make_trigger(self.thresholds)


def _as_float(text: str, default: float) -> float:
    try:
        return float(text)
    except (TypeError, ValueError):
        return default
