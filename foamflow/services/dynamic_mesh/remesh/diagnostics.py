"""Diagnostics bundle of a moving-body remesh run (WP8.5).

``write_bundle(case_dir)`` zips what is needed to understand a stop without access to the machine:

* ``remesh/events.jsonl`` (and the rotated ``events.N.jsonl``): every event, attempt, failure and number;
* the failing candidate's logs, kept by ``preserve_candidate_logs`` at the moment the recovery stops an event
  (the candidate folder is deleted right after, so this is the only chance);
* settings: ``system/remeshDict``, ``constant/dynamicMeshDict``, ``system/controlDict``, ``system/fvSolution``,
  ``system/fvSchemes``;
* runner state: ``remesh/RUN_STATUS.json``, ``LAST_CHUNK.json``, ``runner.json``, ``RUN_ORIGIN.json``, ``windows.json``;
* the tails of ``stdout.log`` / ``stderr.log`` and of the last solver and checkMesh chunk logs;
* ``SUMMARY.txt`` (the named-stop explanation or the failure text, the counts) and ``MANIFEST.json`` (every file with
  its stored and original size, and what was left out and why).

The size is capped (default 20 MB of zip input; each file is cut to its tail when it alone would exceed its share).
Files are added in priority order, so under pressure the logs of old chunks go before the events and the settings.
"""
from __future__ import annotations

import glob
import json
import os
import shutil
import time
import zipfile
from typing import Optional

DEFAULT_CAP_BYTES = 20 * 1024 * 1024
PER_FILE_CAP = 2 * 1024 * 1024            # a log longer than this is cut to its tail
CANDIDATE_LOG_CAP = 256 * 1024            # per preserved candidate log
CANDIDATE_TOTAL_CAP = 4 * 1024 * 1024
FAILED_DIR = 'failed'                    # remesh/failed/<event>/<attempt>/<relative path>
BUNDLE_PREFIX = 'diagnostics_'
KEEP_BUNDLES = 5                         # older bundles in remesh/ are removed

_LOG_NAMES = ('log.', 'snappyHexMesh', 'checkMesh', 'blockMesh', 'surfaceFeatures', 'foamRun', 'checkpoint')
_SETTING_FILES = ('system/remeshDict', 'constant/dynamicMeshDict', 'system/controlDict', 'system/fvSolution',
                  'system/fvSchemes', 'system/snappyHexMeshDict', 'system/blockMeshDict')
_STATE_FILES = ('RUN_STATUS.json', 'LAST_CHUNK.json', 'runner.json', 'RUN_ORIGIN.json', 'windows.json')


def _remesh(case_dir) -> str:
    return os.path.join(str(case_dir), 'remesh')


def _is_log(name: str) -> bool:
    return name.startswith(_LOG_NAMES) or name.endswith(('.log', '.logfile'))


def _tail(path: str, cap: int) -> tuple:
    """(bytes, original size); the last ``cap`` bytes when the file is longer."""
    size = os.path.getsize(path)
    with open(path, 'rb') as fh:
        if size > cap:
            fh.seek(size - cap)
            return b'[... cut to the last %d of %d bytes ...]\n' % (cap, size) + fh.read(), size
        return fh.read(), size


def preserve_candidate_logs(case_dir, event: str) -> int:
    """Copy the logs of the candidates of ``event`` to ``remesh/failed/<event>/`` before they are deleted.

    Called by the recovery's stop path. Only log-like files (``log.*``, ``*.log``, snappy / checkMesh output) are
    kept, each cut to its tail; the total is capped. Returns the number of files kept (0 on any problem: this must
    never get in the way of the stop it documents)."""
    kept = 0
    try:
        src_root = os.path.join(_remesh(case_dir), 'candidates', event)
        if not os.path.isdir(src_root):
            return 0
        dst_root = os.path.join(_remesh(case_dir), FAILED_DIR, event)
        total = 0
        for dirpath, _dirs, files in os.walk(src_root):
            for name in sorted(files):
                if not _is_log(name):
                    continue
                src = os.path.join(dirpath, name)
                data, _ = _tail(src, CANDIDATE_LOG_CAP)
                if total + len(data) > CANDIDATE_TOTAL_CAP:
                    return kept
                dst = os.path.join(dst_root, os.path.relpath(src, src_root))
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                with open(dst, 'wb') as fh:
                    fh.write(data)
                total += len(data)
                kept += 1
    except Exception:
        return kept
    return kept


def _summary(case_dir: str, status: dict) -> str:
    from foamflow.services.dynamic_mesh.remesh import named_stops
    lines = [f'FoamFlow moving-body remesh diagnostics, {time.strftime("%Y-%m-%d %H:%M:%S")}',
             f'case: {os.path.abspath(case_dir)}',
             f'run state: {status.get("state", "(no RUN_STATUS.json)")}',
             f'time: {status.get("time", "-")}   events: {status.get("events", "-")}   '
             f'accepted: {status.get("accepted", "-")}   rollbacks: {status.get("rollbacks", "-")}', '']
    expl = named_stops.explain_status(status)
    if expl is not None:
        lines.append(expl.text())
    elif status.get('message'):
        lines += ['Message:', str(status['message'])]
    return '\n'.join(lines) + '\n'


def _candidates(case_dir: str) -> list:
    """(archive name, path, cap) in priority order, then the optional older logs."""
    cd = str(case_dir)
    rem = _remesh(cd)
    out = []
    for p in sorted(glob.glob(os.path.join(rem, 'events*.jsonl'))):
        out.append((f'remesh/{os.path.basename(p)}', p, 8 * 1024 * 1024))
    for rel in _SETTING_FILES:
        p = os.path.join(cd, *rel.split('/'))
        if os.path.isfile(p):
            out.append((rel, p, PER_FILE_CAP))
    for name in _STATE_FILES:
        p = os.path.join(rem, name)
        if os.path.isfile(p):
            out.append((f'remesh/{name}', p, PER_FILE_CAP))
    failed = os.path.join(rem, FAILED_DIR)
    if os.path.isdir(failed):
        for dirpath, _d, files in os.walk(failed):
            for name in sorted(files):
                p = os.path.join(dirpath, name)
                out.append(('remesh/' + os.path.relpath(p, rem).replace(os.sep, '/'), p, CANDIDATE_LOG_CAP))
    for name in ('stdout.log', 'stderr.log'):
        p = os.path.join(cd, name)
        if os.path.isfile(p):
            out.append((name, p, PER_FILE_CAP))
    # the most recent chunk logs first (solver, then checkMesh)
    logs = [p for p in glob.glob(os.path.join(cd, 'log.*')) if os.path.isfile(p)]
    for p in sorted(logs, key=os.path.getmtime, reverse=True):
        out.append((os.path.basename(p), p, 512 * 1024))
    return out


def write_bundle(case_dir, out_path: Optional[str] = None, cap_bytes: int = DEFAULT_CAP_BYTES,
                 status: Optional[dict] = None) -> str:
    """Write the diagnostics zip and return its path (``remesh/diagnostics_<state>_<stamp>.zip`` by default).

    ``cap_bytes`` bounds the uncompressed content; files that do not fit are listed in MANIFEST.json under
    ``skipped`` with their size."""
    from foamflow.services.dynamic_mesh.remesh import run_controller as rc
    case_dir = str(case_dir)
    status = status if status is not None else (rc.read_status(case_dir) or {})
    os.makedirs(_remesh(case_dir), exist_ok=True)
    if out_path is None:
        stamp = time.strftime('%Y%m%d_%H%M%S')
        out_path = os.path.join(_remesh(case_dir), f'{BUNDLE_PREFIX}{status.get("state") or "run"}_{stamp}.zip')
    summary = _summary(case_dir, status).encode('utf-8')
    manifest = {'case': os.path.abspath(case_dir), 'status': status, 'cap_bytes': int(cap_bytes),
                'files': [], 'skipped': []}
    used = len(summary)
    tmp = out_path + '.part'
    with zipfile.ZipFile(tmp, 'w', zipfile.ZIP_DEFLATED) as zf:
        zf.writestr('SUMMARY.txt', summary)
        for arc, path, cap in _candidates(case_dir):
            try:
                room = cap_bytes - used - 4096              # keep room for the manifest
                if room <= 0:
                    manifest['skipped'].append({'file': arc, 'bytes': os.path.getsize(path), 'why': 'size cap'})
                    continue
                data, size = _tail(path, min(cap, room))
                zf.writestr(arc, data)
                used += len(data)
                manifest['files'].append({'file': arc, 'bytes': len(data), 'original_bytes': size,
                                          'cut': len(data) < size})
            except OSError as ex:
                manifest['skipped'].append({'file': arc, 'bytes': 0, 'why': f'{type(ex).__name__}: {ex}'})
        zf.writestr('MANIFEST.json', json.dumps(manifest, indent=1, default=str))
    os.replace(tmp, out_path)
    old = sorted(glob.glob(os.path.join(_remesh(case_dir), BUNDLE_PREFIX + '*.zip')), key=os.path.getmtime)
    for p in old[:-KEEP_BUNDLES]:                      # repeated stops must not fill the disk
        try:
            os.remove(p)
        except OSError:
            pass
    return out_path


def latest_bundle(case_dir) -> str:
    """Path of the newest bundle in ``remesh/`` or ''."""
    found = sorted(glob.glob(os.path.join(_remesh(case_dir), BUNDLE_PREFIX + '*.zip')), key=os.path.getmtime)
    return found[-1] if found else ''


def clear_failed(case_dir) -> None:
    """Forget the preserved candidate logs (a run that starts afresh)."""
    shutil.rmtree(os.path.join(_remesh(case_dir), FAILED_DIR), ignore_errors=True)
