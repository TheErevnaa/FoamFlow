"""Move old time directories out of the case root (run cost item R1).

Every solver step gets slower as time directories pile up in the case (OpenFOAM lists them at each start and
each ``findInstance``; over /mnt/e on 9P: 10 steps take 7.5 s with one time directory, 27 s with 41). After
an accepted chunk the driver can move the old ones to ``<case>/remesh/archive/<time>`` (a rename on the same
filesystem; nothing is deleted).

What stays in the case root
---------------------------
* the earliest time directory and the time the run started from,
* the newest ``keep_times`` time directories,
* every time directory that is the NEWEST provider (at or before the latest time) of some mesh file.
  OpenFOAM finds the mesh of the latest time by ``findInstance``: for each of ``points``, ``faces``,
  ``owner``, ``neighbour``, ``boundary``, ``cellZones``, ``pointZones``, ``faceZones`` (and the
  ``fvMesh/polyFaces`` state of non-conformal meshes) it walks back through the time directories to the first
  that holds ``polyMesh/<file>`` (or ``<region>/polyMesh/<file>``); the constant directory is the last
  stop. A moving-mesh run writes ``points`` in every time directory but ``faces``/zones only where the topology
  changed, so the directory that last wrote them has to stay. ``*_before_<event>`` directories (retired
  instances) are not read by OpenFOAM and do not count.

Archive modes (``mode``; the default ``rename`` is the behaviour described above)
------------------------------------------------------------------------------
* ``rename``   -> ``<case>/remesh/archive/<time>``: same drive, frees nothing.
* ``compress`` -> ``<case>/remesh/archive/<time>.tar.gz``: the directory is packed (gzip) and removed.
* ``move``     -> ``<archive_dir>/<project>-<case>-<path hash>/<time>``: another folder or drive; frees the run
  drive. The folder must not be, hold or sit inside the case or its project folder; an existing archive is
  never overwritten (the new copy gets the next free name).
* ``delete``   -> removed. Restart and rollback still work from what is kept: the kept set holds every mesh
  provider of the latest time, the newest times and the start time; a deleted time's retired
  ``*_before_<event>`` instances belonged to mesh states no kept checkpoint asks for.
``remesh/archive/INDEX.json`` records where each moved time went; :func:`restore_archived_times` reads it.

Rollback needs the archive back: :func:`restore_archived_times` puts the directories into the case again
(``RemeshDriver`` calls it before undoing an accepted event, so the retired mesh instances are all in place).
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import tarfile
import tempfile
from typing import Iterable, Optional

ARCHIVE_SUBDIR = os.path.join('remesh', 'archive')
_MESH_DIRS = ('polyMesh', 'fvMesh')


def archive_root(case_dir: str) -> str:
    return os.path.join(case_dir, ARCHIVE_SUBDIR)


def _times(root: str) -> list:
    out = []
    try:
        names = os.listdir(root)
    except OSError:
        return out
    for n in names:
        if os.path.isdir(os.path.join(root, n)):
            try:
                out.append((float(n), n))
            except ValueError:
                pass
    return sorted(out)


def _mesh_files(time_dir: str) -> set:
    """Relative paths of the mesh files a time directory holds: ``polyMesh/x``, ``fvMesh/x``, ``<region>/polyMesh/x``."""
    found = set()
    try:
        entries = os.listdir(time_dir)
    except OSError:
        return found
    for e in entries:
        p = os.path.join(time_dir, e)
        if not os.path.isdir(p):
            continue
        if e in _MESH_DIRS:
            for dp, _dn, fn in os.walk(p):
                for f in fn:
                    found.add(os.path.relpath(os.path.join(dp, f), time_dir).replace(os.sep, '/'))
        else:
            for sub in _MESH_DIRS:
                q = os.path.join(p, sub)
                if os.path.isdir(q):
                    for dp, _dn, fn in os.walk(q):
                        for f in fn:
                            found.add(os.path.relpath(os.path.join(dp, f), time_dir).replace(os.sep, '/'))
    return found


def mesh_instance_times(case_dir: str) -> set:
    """Names of the time directories that are the newest provider of some mesh file for the latest time."""
    times = _times(case_dir)
    seen: set = set()
    keep: set = set()
    for _t, name in reversed(times):
        new = _mesh_files(os.path.join(case_dir, name)) - seen
        if new:
            keep.add(name)
            seen |= new
    return keep


def times_to_keep(case_dir: str, keep_times: int = 3, start_time: Optional[str] = None) -> set:
    times = _times(case_dir)
    if not times:
        return set()
    keep = {times[0][1], times[-1][1]}
    keep.update(n for _t, n in times[-max(1, int(keep_times)):])
    if start_time is not None:
        try:
            sv = float(start_time)
            keep.update(n for t, n in times if abs(t - sv) <= 1e-12)
        except ValueError:
            pass
    keep |= mesh_instance_times(case_dir)
    return keep


ARCHIVE_MODES = ('rename', 'compress', 'move', 'delete')
INDEX_NAME = 'INDEX.json'


def _index_path(case_dir: str) -> str:
    return os.path.join(archive_root(case_dir), INDEX_NAME)


def _read_index(case_dir: str) -> dict:
    try:
        with open(_index_path(case_dir), encoding='utf-8') as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_index(case_dir: str, index: dict) -> None:
    os.makedirs(archive_root(case_dir), exist_ok=True)
    tmp = _index_path(case_dir) + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as fh:
        json.dump(index, fh, indent=1, sort_keys=True)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, _index_path(case_dir))


def external_archive_root(case_dir: str, archive_dir: str) -> str:
    """``<archive_dir>/<project>-<case>-<hash>``: one folder per case, keyed by the case's full path, so two
    projects can share an archive folder even when both case folders have the same name."""
    case = os.path.realpath(case_dir)
    parent, name = os.path.split(case)
    digest = hashlib.sha1(os.path.normcase(case).encode('utf-8')).hexdigest()[:12]
    return os.path.join(archive_dir, f'{os.path.basename(parent) or "root"}-{name}-{digest}')


def _same_or_inside(path: str, folder: str) -> bool:
    """True when ``path`` is ``folder`` or lies below it (both resolved)."""
    path = os.path.normcase(os.path.realpath(path))
    folder = os.path.normcase(os.path.realpath(folder))
    try:
        return os.path.commonpath([path, folder]) == folder
    except ValueError:                                   # different drives
        return False


def _protected_folders(case_dir: str) -> list:
    """The case folder and, when the case is the ``case`` folder of a project, the project folder."""
    case = os.path.realpath(case_dir)
    out = [case]
    if os.path.basename(case) == 'case':
        out.append(os.path.dirname(case))
    return out


def check_archive_dir(case_dir: str, archive_dir: str) -> None:
    """Raise ``ValueError`` when ``archive_dir`` is, holds or sits inside the case or its project folder."""
    for folder in _protected_folders(case_dir):
        if _same_or_inside(archive_dir, folder):
            raise ValueError(f'the archive folder {archive_dir} is inside the project folder {folder}; '
                             'choose a folder outside the project')
        if _same_or_inside(folder, archive_dir):
            raise ValueError(f'the archive folder {archive_dir} holds the project folder {folder}; '
                             'choose a folder outside the project')


def _free_name(path: str) -> str:
    """``path`` or the first ``path~N`` for which neither it nor its ``.part`` exists."""
    candidate, n = path, 0
    while os.path.lexists(candidate) or os.path.lexists(candidate + '.part'):
        n += 1
        candidate = f'{path}~{n}'
    return candidate


def pack_dir(src: str, dst_tar_gz: str) -> None:
    """``src`` -> ``dst_tar_gz`` (the archive holds the directory under its own name). Written to a temporary name
    and renamed, so a full disk leaves no half archive; ``src`` is untouched."""
    tmp = dst_tar_gz + '.tmp'
    try:
        with tarfile.open(tmp, 'w:gz', compresslevel=6) as tf:
            tf.add(src, arcname=os.path.basename(src))
        os.replace(tmp, dst_tar_gz)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def unpack_dir(tar_gz: str, dst_parent: str) -> str:
    """Extract ``tar_gz`` into ``dst_parent`` through a temporary folder; returns the extracted name."""
    stage = tempfile.mkdtemp(prefix='.unpack_', dir=dst_parent)
    try:
        with tarfile.open(tar_gz, 'r:gz') as tf:
            members = tf.getmembers()
            top = {m.name.split('/')[0] for m in members}
            root = os.path.realpath(stage)
            for m in members:                              # refuse paths that leave the stage
                if not os.path.realpath(os.path.join(stage, m.name)).startswith(root):
                    raise OSError(f'unsafe path in {tar_gz}: {m.name}')
            tf.extractall(stage)
        if len(top) != 1:
            raise OSError(f'{tar_gz}: expected one top folder, found {sorted(top)}')
        name = next(iter(top))
        final = os.path.join(dst_parent, name)
        if os.path.exists(final):
            shutil.rmtree(final, ignore_errors=True)
        os.replace(os.path.join(stage, name), final)
        return name
    finally:
        shutil.rmtree(stage, ignore_errors=True)


def _archive_one(case_dir: str, name: str, mode: str, archive_dir: str, index: dict) -> None:
    src = os.path.join(case_dir, name)
    if mode == 'rename':
        dst = os.path.join(archive_root(case_dir), name)
        os.makedirs(archive_root(case_dir), exist_ok=True)
        if os.path.exists(dst):                       # the same time written again after a rollback
            shutil.rmtree(dst, ignore_errors=True)
        os.replace(src, dst)
    elif mode == 'compress':
        os.makedirs(archive_root(case_dir), exist_ok=True)
        pack_dir(src, os.path.join(archive_root(case_dir), name + '.tar.gz'))
        shutil.rmtree(src)
    elif mode == 'move':
        check_archive_dir(case_dir, archive_dir)
        root = external_archive_root(case_dir, archive_dir)
        os.makedirs(root, exist_ok=True)
        dst = _free_name(os.path.join(root, name))       # never overwrite an earlier archive
        tmp = dst + '.part'
        try:
            shutil.copytree(src, tmp)
        except BaseException:
            shutil.rmtree(tmp, ignore_errors=True)
            raise
        os.replace(tmp, dst)
        index[name] = {'kind': 'moved', 'path': dst}
        _write_index(case_dir, index)                 # recorded before the original goes
        shutil.rmtree(src)
    elif mode == 'delete':
        shutil.rmtree(src)
    else:
        raise ValueError(f'unknown archive mode {mode!r}')


def archive_old_times(case_dir: str, keep_times: int = 3, start_time: Optional[str] = None, *,
                      mode: str = 'rename', archive_dir: str = '') -> list:
    """Archive the time directories not in :func:`times_to_keep` (see the module doc for ``mode``).
    Returns their names. A ``move`` without ``archive_dir`` raises ``ValueError`` before anything is touched."""
    if mode not in ARCHIVE_MODES:
        raise ValueError(f'unknown archive mode {mode!r}')
    if mode == 'move' and not archive_dir:
        raise ValueError('archive mode move needs an archive folder')
    if mode == 'move':
        check_archive_dir(case_dir, archive_dir)
    keep = times_to_keep(case_dir, keep_times, start_time)
    index = _read_index(case_dir) if mode == 'move' else {}
    moved = []
    for _t, name in _times(case_dir):
        if name in keep:
            continue
        _archive_one(case_dir, name, mode, archive_dir, index)
        moved.append(name)
    return moved


def _archived_entries(case_dir: str) -> dict:
    """{name: (kind, path)} over everything archived: renamed folders, packed ``.tar.gz`` and moved folders."""
    out = {}
    root = archive_root(case_dir)
    try:
        names = os.listdir(root)
    except OSError:
        names = []
    for n in names:
        p = os.path.join(root, n)
        if os.path.isdir(p):
            try:
                float(n)
            except ValueError:
                continue
            out[n] = ('dir', p)
        elif n.endswith('.tar.gz'):
            try:
                float(n[:-7])
            except ValueError:
                continue
            out[n[:-7]] = ('tar', p)
    for n, rec in _read_index(case_dir).items():
        if isinstance(rec, dict) and rec.get('kind') == 'moved' and os.path.isdir(rec.get('path', '')):
            out.setdefault(n, ('moved', rec['path']))
    return out


def archived_times(case_dir: str) -> list:
    return sorted(_archived_entries(case_dir), key=float)


def archive_bytes(case_dir: str) -> int:
    """Bytes the archive holds (renamed, packed and moved folders)."""
    total = 0
    for _k, p in _archived_entries(case_dir).values():
        if os.path.isfile(p):
            total += os.path.getsize(p)
            continue
        for dp, _dn, fn in os.walk(p):
            for f in fn:
                try:
                    total += os.path.getsize(os.path.join(dp, f))
                except OSError:
                    pass
    return total


def restore_archived_times(case_dir: str, names: Optional[Iterable[str]] = None, *, overwrite: bool = False) -> list:
    """Move archived time directories (all, or ``names``) back into the case root. Returns the names restored.

    Works for every archive mode that keeps the data (renamed, packed, moved); deleted times are gone.
    A name that already exists in the root is left alone (``overwrite=False``) or replaced by the archived copy.
    For post-processing: the restored directories carry the mesh instances they were written with, so restore
    them into a copy of the case, not into a case you are going to run on.
    """
    entries = _archived_entries(case_dir)
    wanted_set = None if names is None else set(names)
    wanted = [n for n in sorted(entries, key=float) if wanted_set is None or n in wanted_set]
    index = _read_index(case_dir)
    before = dict(index)
    back = []
    for name in wanted:
        kind, src = entries[name]
        dst = os.path.join(case_dir, name)
        if os.path.exists(dst):
            if not overwrite:
                continue
            shutil.rmtree(dst, ignore_errors=True)
        if kind == 'dir':
            os.replace(src, dst)
        elif kind == 'tar':
            unpack_dir(src, case_dir)
            os.remove(src)
        else:                                          # moved: copy back, then drop the external copy
            if any(_same_or_inside(folder, src) or _same_or_inside(src, folder)
                   for folder in _protected_folders(case_dir)):
                continue                                   # an index entry pointing into the project: keep it
            tmp = dst + '.part'
            shutil.rmtree(tmp, ignore_errors=True)
            shutil.copytree(src, tmp)
            os.replace(tmp, dst)
            _dropOwnMovedCopy(case_dir, src)   # FA-A61-3
            index.pop(name, None)
        back.append(name)
    if index != before:
        if index:
            _write_index(case_dir, index)
        elif os.path.isfile(_index_path(case_dir)):
            os.remove(_index_path(case_dir))
    return back


def _dropOwnMovedCopy(case_dir: str, src: str) -> None:
    """FA-A61-3: delete a moved time's external copy only when it lies in THIS case's archive folder
    (external_archive_root, keyed by the case path). A copied project's INDEX.json still points at the
    original project's archive; those times are copied back and left in place for the original."""
    own = external_archive_root(case_dir, os.path.dirname(os.path.dirname(os.path.realpath(src))))
    if os.path.normcase(os.path.realpath(os.path.dirname(src))) == os.path.normcase(os.path.realpath(own)):
        shutil.rmtree(src, ignore_errors=True)
