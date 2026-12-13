# -*- coding: utf-8 -*-
"""Guards for ``results().expressions`` output handling (fix wave AH, stream EX).

P1-02  :func:`output_stats` / :func:`stale_outputs` -- Materialize registers a field
       only when this run wrote it (a runner that exits 0 without writing left the
       old file in place, and that file used to be claimed as fresh output).
       :func:`purge_verdict` -- Purge deletes a file only while its bytes still
       match the ownership hash recorded at Materialize.
P1-03  :func:`isolated_case` -- Evaluate runs in a throw-away copy of the case, so
       a run (successful, failed or cancelled) can neither overwrite a live field
       nor leave producer fields behind in the live time directory.
P3-01  :func:`dimensions_text` -- the array form of the declared dimensions is
       turned into the string form without rounding, so both forms meet the one
       "seven integers" rule of the base validator and get its error.
"""
from __future__ import annotations

import numbers
import os
import shutil
import stat
import uuid
from contextlib import contextmanager
from pathlib import Path

SANDBOX_DIR = '.foamflow_eval'
_REPARSE_POINT = getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0x400)


# ------------------------------------------------------------------ P3-01
def dimensions_text(values) -> str:
    """``[0, 1, -1, 0, 0, 0, 0]`` -> ``'[0 1 -1 0 0 0 0]'``.

    An integral number (``1``, ``1.0``, a numpy integer) is written as an
    integer; anything else (``0.5``, a bool, text) is written as it is, so the
    base validator refuses it exactly as it refuses the same string."""
    out = []
    for v in values:
        if isinstance(v, bool):
            out.append(str(v))
        elif isinstance(v, numbers.Integral):
            out.append(str(int(v)))
        elif isinstance(v, numbers.Real) and float(v).is_integer():
            out.append(str(int(v)))
        else:
            out.append(str(v))
    return '[' + ' '.join(out) + ']'


# ------------------------------------------------------------------ P1-02 Materialize
def _stat(path):
    try:
        st = os.stat(path)
    except OSError:
        return None
    return (st.st_mtime_ns, st.st_size)


def output_stats(paths) -> dict:
    """``{str(path): (mtime_ns, size) | None}`` taken before the run."""
    return {str(p): _stat(p) for p in paths}


def stale_outputs(before: dict, paths) -> list:
    """The paths that existed before the run and that the run did not rewrite."""
    out = []
    for p in paths:
        old = before.get(str(p))
        if old is not None and _stat(p) == old:
            out.append(str(p))
    return out


# ------------------------------------------------------------------ FA-A57-4
def owned_output_path(case_root, recorded) -> Path | None:
    """The file a recorded output path names in THIS case, or None.

    The record holds paths relative to the case root; an older absolute path is
    accepted only when it resolves inside the case root.  A copied project
    therefore never deletes the field files of the project it was copied from."""
    if not recorded:
        return None
    root = Path(case_root).resolve()
    p = Path(recorded)
    p = (p if p.is_absolute() else root / p).resolve()
    try:
        p.relative_to(root)
    except ValueError:
        return None
    return p


def case_relative_outputs(entries, case_root) -> list:
    """``entries`` with each path inside the case root stored relative to it
    (POSIX form); a path outside it is kept as is (Purge refuses it)."""
    root = Path(case_root).resolve()
    out = []
    for e in entries:
        p = Path(e.get('path', ''))
        try:
            rel = (p if p.is_absolute() else root / p).resolve().relative_to(root).as_posix()
        except (ValueError, OSError):
            out.append(e)
            continue
        out.append(dict(e, path=rel))
    return out


# ------------------------------------------------------------------ P1-02 Purge
def purge_verdict(entry: dict, sha256) -> str:
    """'delete' (bytes match the recorded hash), 'gone' (no file) or 'modified'.

    An entry without a recorded hash cannot prove ownership: 'modified'."""
    p = Path(entry.get('path', ''))
    if not p.is_file():
        return 'gone'
    recorded = entry.get('sha256')
    try:
        return 'delete' if recorded and sha256(p) == recorded else 'modified'
    except OSError:
        return 'modified'


# ------------------------------------------------------------------ P1-03 Evaluate
def _is_link(path) -> bool:
    try:
        st = os.lstat(path)
    except OSError:
        return False
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st, 'st_file_attributes', 0) & _REPARSE_POINT)


def remove_tree(path) -> None:
    """Delete ``path`` without ever descending through a link or junction (a link
    the run made, e.g. a wmake lnInclude, is removed as a link, its target kept)."""
    path = Path(path)
    if _is_link(path):
        try:
            os.unlink(path)
        except OSError:
            try:
                os.rmdir(path)
            except OSError:
                pass
        return
    if path.is_dir():
        for child in list(path.iterdir()):
            remove_tree(child)
        try:
            os.rmdir(path)
        except OSError:
            pass
    elif path.exists():
        try:
            os.chmod(path, stat.S_IWRITE)
            os.unlink(path)
        except OSError:
            pass


def _copy_dir(src: Path, dst: Path) -> None:
    # Real copies (no hard links): a write in the copy must never reach a live file.
    shutil.copytree(src, dst, symlinks=False)


def make_isolated_case(case_root, time_name: str) -> Path:
    """A copy of the case that a post-processing run at ``time_name`` needs:
    ``system``, ``constant``, the time directory and, for a decomposed case, each
    ``processor*`` directory's ``constant`` and time directory.  It is made inside
    the case (same drive, same path rules) under ``.foamflow_eval``."""
    root = Path(case_root)
    sandbox = root / SANDBOX_DIR / uuid.uuid4().hex[:12]
    sandbox.mkdir(parents=True)
    try:
        for name in ('system', 'constant', str(time_name)):
            if (root / name).is_dir():
                _copy_dir(root / name, sandbox / name)
        for proc in sorted(root.glob('processor*')):
            if not proc.is_dir() or _is_link(proc):
                continue
            for name in ('constant', str(time_name)):
                if (proc / name).is_dir():
                    _copy_dir(proc / name, sandbox / proc.name / name)
    except BaseException:
        discard_isolated_case(sandbox)
        raise
    return sandbox


def discard_isolated_case(sandbox) -> None:
    sandbox = Path(sandbox)
    remove_tree(sandbox)
    parent = sandbox.parent
    if parent.name == SANDBOX_DIR:
        try:
            parent.rmdir()          # only when empty: another evaluate may be using it
        except OSError:
            pass


@contextmanager
def isolated_case(case_root, time_name: str):
    """``with isolated_case(root, '1') as sandbox:`` -- removed on success, failure
    and cancellation alike."""
    sandbox = make_isolated_case(case_root, time_name)
    try:
        yield sandbox
    finally:
        discard_isolated_case(sandbox)
