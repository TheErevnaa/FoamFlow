#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Backup, output check and rollback for Hybrid (potentialFoam) initialisation.

AH HY / P1-04. potentialFoam writes U and phi, plus Phi with `-writePhi` and
the pressure field (named by `-pName`, default p) with `-writep`, into the
START-TIME directory of the mesh it runs on: `<case>/<time>/` for a serial run,
`<case>/processor*/<time>/` for a parallel one. The guard snapshots every
directory the run can write before it starts, checks afterwards that each
output the chosen options promise was freshly written in the directories of
the actual layout, and on failure or cancel puts the fields back byte for byte
and removes what the run created. It reports a restoration only after reading
the directories back and finding them as they were.

On a case-insensitive file system `Phi` and `phi` are ONE directory entry, so
all names are compared case-folded there (see Phi.caseFilesystemIsCaseSensitive).
"""
import logging
import os
import re
import shutil
from pathlib import Path

logger = logging.getLogger(__name__)

_TIME_RE = re.compile(r'^[-+]?[0-9]*\.?[0-9]+([eE][-+]?[0-9]+)?$')


def _isTime(name: str) -> bool:
    return bool(_TIME_RE.fullmatch(name))


def potentialFlowOutputs(args) -> list:
    """The field files a potentialFoam argument list will write."""
    args = list(args or ())
    out = ['U', 'phi']
    if '-writePhi' in args:
        out.append('Phi')
    if '-writep' in args:
        pname = 'p'
        if '-pName' in args:
            i = args.index('-pName')
            if i + 1 < len(args):
                pname = args[i + 1]
        out.append(pname)
    return out


def phiCollisionError(args, caseSensitive: bool):
    """A refusal sentence when `-writePhi` cannot work in this case folder."""
    if '-writePhi' in list(args or ()) and not caseSensitive:
        return ('Hybrid initialisation cannot write the velocity potential '
                '(Write Phi, -writePhi) in this case folder: its file system '
                'does not tell "Phi" from "phi", so potentialFoam would write '
                'the potential and the flux into the same file. Turn off '
                'Write Phi, or keep the case in a case-sensitive folder. '
                'Nothing was changed.')
    return None


def _resolveTimeName(parent: Path, startTime: str) -> str:
    """The existing directory name for `startTime` (0.5 may be 0.50), else as given."""
    try:
        target = float(startTime)
    except (TypeError, ValueError):
        return str(startTime)
    try:
        for d in parent.iterdir():
            if d.is_dir() and _isTime(d.name):
                try:
                    if float(d.name) == target:
                        return d.name
                except ValueError:
                    continue
    except OSError:
        pass
    return str(startTime)


def replaceBytes(path, data: bytes):
    """FA-A61-8: write beside the file and swap it in, so a crash mid-restore
    cannot leave a truncated file with the original bytes gone."""
    tmp = path.with_name(path.name + '.foamflow_tmp')
    tmp.write_bytes(data)
    os.replace(tmp, path)


class HybridInitGuard:
    """Snapshot -> run -> verify or restore, for one potentialFoam run."""

    def __init__(self, caseRoot, startTime, args, parallelOn: bool,
                 caseSensitive: bool):
        self._root = Path(caseRoot)
        self._startTime = str(startTime or '0')
        self._outputs = potentialFlowOutputs(args)
        self._parallel = bool(parallelOn)
        self._sensitive = bool(caseSensitive)
        self._processors = sorted(self._root.glob('processor[0-9]*'))
        # Every parent whose time directories the run could write.
        self._parents = [self._root, *self._processors]
        self._timeDirsBefore = {}   # parent -> set of time-dir keys
        self._dirs = {}             # target dir -> None (absent) | {key: (name, bytes|None, mtime_ns)}

    # -- naming ------------------------------------------------------------
    def _key(self, name: str) -> str:
        return name if self._sensitive else name.casefold()

    def _targetDir(self, parent: Path) -> Path:
        return parent / _resolveTimeName(parent, self._startTime)

    def targetDirs(self) -> list:
        """Directories where the outputs must appear for the actual layout."""
        if self._parallel and self._processors:
            return [self._targetDir(p) for p in self._processors]
        return [self._targetDir(self._root)]

    def _watched(self) -> set:
        return {self._key(n) for n in self._outputs}

    # -- snapshot ----------------------------------------------------------
    def _listing(self, d: Path) -> dict:
        out = {}
        for e in d.iterdir():
            data = None
            try:
                st = e.stat()
                mtime = st.st_mtime_ns
            except OSError:
                mtime = None
            if e.is_file() and self._key(e.name) in self._watched():
                data = e.read_bytes()
            out[self._key(e.name)] = (e.name, data, mtime, e.is_dir())
        return out

    def snapshot(self):
        """Record the directories the run can touch. Raises OSError if unreadable."""
        for parent in self._parents:
            keys = set()
            if parent.is_dir():
                keys = {self._key(d.name) for d in parent.iterdir()
                        if d.is_dir() and _isTime(d.name)}
            self._timeDirsBefore[parent] = keys
            d = self._targetDir(parent)
            self._dirs[d] = self._listing(d) if d.is_dir() else None
        self._keepStandardCopy()

    # -- success check -----------------------------------------------------
    def missingOutputs(self) -> list:
        """Outputs the options promise that the run did not freshly write."""
        missing = []
        for d in self.targetDirs():
            before = self._dirs.get(d)
            now = self._listing(d) if d.is_dir() else {}
            for name in self._outputs:
                k = self._key(name)
                cur = now.get(k)
                if cur is None or cur[3]:
                    missing.append(str(d / name))
                    continue
                old = (before or {}).get(k)
                if old is None:
                    continue                    # created by the run
                if cur[2] != old[2] or cur[1] != old[1]:
                    continue                    # rewritten by the run
                missing.append(str(d / name))
        return missing

    def removeVolumetricPhi(self) -> list:
        """Delete the volumetric phi in every target dir; return the failures."""
        failed = []
        for d in self.targetDirs():
            if not d.is_dir():
                continue
            for e in d.iterdir():
                if e.is_file() and self._key(e.name) == self._key('phi'):
                    try:
                        e.unlink()
                    except OSError:
                        failed.append(str(e))
        return failed

    # -- rollback ----------------------------------------------------------
    @staticmethod
    def _remove(path: Path):
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path)
        else:
            path.unlink()

    def restore(self) -> list:
        """Put every watched directory back; return what could not be restored.

        An empty list means the directories were read back and match the
        snapshot (names and bytes of the field files the run can write).
        """
        problems = []
        for d, before in self._dirs.items():
            try:
                if before is None:
                    if d.exists():
                        self._remove(d)
                    continue
                if not d.is_dir():
                    d.mkdir(parents=True, exist_ok=True)
                # 1. remove what the run created (first, so a case-folded
                #    collision is cleared before the old bytes go back)
                for e in list(d.iterdir()):
                    if self._key(e.name) not in before:
                        self._remove(e)
                # 2. write back the field files the run can rewrite
                for k, (name, data, _m, _isdir) in before.items():
                    if data is None:
                        continue
                    cur = next((e for e in d.iterdir() if self._key(e.name) == k), None)
                    if cur is not None and (cur.name != name or cur.is_dir()):
                        self._remove(cur)
                        cur = None
                    if cur is None or cur.read_bytes() != data:
                        replaceBytes(d / name, data)
            except OSError as e:
                problems.append(f'{d}: {e}')
        # 3. time directories the run created elsewhere (another start time)
        for parent, keys in self._timeDirsBefore.items():
            if not parent.is_dir():
                continue
            for t in list(parent.iterdir()):
                if t.is_dir() and _isTime(t.name) and self._key(t.name) not in keys:
                    try:
                        self._remove(t)
                    except OSError as e:
                        problems.append(f'{t}: {e}')
        self._dropStandardCopy()
        problems.extend(self._verify())
        return problems

    def _verify(self) -> list:
        bad = []
        for d, before in self._dirs.items():
            if before is None:
                if d.exists():
                    bad.append(f'{d} (created by the run, still there)')
                continue
            if not d.is_dir():
                bad.append(f'{d} (missing)')
                continue
            try:
                now = self._listing(d)
            except OSError as e:
                bad.append(f'{d}: {e}')
                continue
            for k in set(now) - set(before):
                bad.append(str(d / now[k][0]))
            for k, (name, data, _m, _isdir) in before.items():
                cur = now.get(k)
                if cur is None or cur[0] != name or (data is not None and cur[1] != data):
                    bad.append(str(d / name))
        return bad

    # -- AK P302: the Standard field for the initialization diagnostics --
    def _keepStandardCopy(self):
        """Keep the pre-run U and phi of a serial run beside the case folder
        (never inside it), for the Standard / Hybrid diagnostics."""
        from foamflow.services.initialization.init_diagnostics_run import (
            STANDARD_COPY_FILES, keepStandardCopy)
        files = {}
        if not (self._parallel and self._processors):
            before = self._dirs.get(self._targetDir(self._root)) or {}
            for name in STANDARD_COPY_FILES:
                entry = before.get(self._key(name))
                if entry is not None and entry[1] is not None:
                    files[name] = entry[1]
        keepStandardCopy(self._root, files)

    def _dropStandardCopy(self):
        """A rolled-back run leaves no kept Standard field behind."""
        from foamflow.services.initialization.init_diagnostics_run import removeStandardCopy
        removeStandardCopy(self._root)
