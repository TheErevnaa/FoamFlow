# -*- coding: utf-8 -*-
"""Rules of the family ``case_tools``: the main window's Case Tools menu and the
"Preview Generated Files" dialog, on a case folder given as a path.

The window's slots ask their questions (a box) and show the outcome (a box or the
status bar); what they do to the case folder is here, with no widget.
"""
from __future__ import annotations

import os
import platform
import re
import shutil
import subprocess
from pathlib import Path

PREVIEW_DIRS = ('0', 'constant', 'system')
PREVIEW_DEPTH = 2                 # below each of PREVIEW_DIRS: three levels are listed
LEGACY_KEYWORDS = ('TSLAeroFoam', 'UTSLAeroFoam', 'NFoam', 'NextFOAM')
ESSENTIAL_FILES = ('controlDict', 'fvSchemes', 'fvSolution')


class CaseToolsInputError(ValueError):
    """A path outside the case, or no such file (the reason is the sentence)."""

    def __init__(self, reason: str, text: str):
        super().__init__(text)
        self.reason = reason


# --------------------------------------------------------------------------- time directories

def time_names(root: Path) -> list:
    """The time folders of the case and of every processorN folder (one list, by value)."""
    from foamflow.services.case_tools import CaseTools
    parents = [root] + sorted(d for d in root.iterdir() if d.is_dir() and re.fullmatch(r'processor[0-9]+', d.name))
    return sorted({t for parent in parents for t in CaseTools.get_time_directories(parent)}, key=float)


def time_dirs_plan(root: Path) -> dict:
    """What Clean Intermediate Time Directories removes: every time but the start
    (earliest) and the latest, in the case and in every processorN folder."""
    times = time_names(root)
    keep = sorted({times[0], times[-1]}, key=float) if times else []
    return {'times': times, 'keep': keep, 'remove': [t for t in times if t not in keep]}


def clean_time_dirs(root: Path) -> int:
    """Remove them; the results caches are dropped when anything went. Returns the count."""
    from foamflow.services.case_tools import CaseTools
    from foamflow.openfoam.file_system import _invalidateResults
    count = CaseTools.clean_intermediate_times(root, True, True)
    if count:
        _invalidateResults('intermediate time directories deleted')
    return count


# --------------------------------------------------------------------------- postProcessing

def post_processing_dir(root: Path) -> Path:
    return root / 'postProcessing'


def post_processing_plan(root: Path) -> dict:
    pp = post_processing_dir(root)
    entries = sorted(p.name for p in pp.iterdir()) if pp.is_dir() else []
    return {'exists': pp.exists(), 'path': str(pp), 'entries': entries}


def clean_post_processing(root: Path) -> None:
    shutil.rmtree(post_processing_dir(root), True)


# --------------------------------------------------------------------------- .foam marker, folder

def create_foam_file() -> Path:
    from foamflow.openfoam.file_system import FileSystem
    foam = FileSystem.foamFilePath()
    foam.touch()
    return foam


def open_folder(root: Path) -> str:
    """Show the folder in the system's file browser; returns how."""
    if platform.system() == 'Windows':
        os.startfile(str(root))
        return 'startfile'
    if platform.system() == 'Darwin':
        subprocess.Popen(['open', str(root)], **no_window_kwargs())
        return 'open'
    subprocess.Popen(['xdg-open', str(root)], **no_window_kwargs())
    return 'xdg-open'


# --------------------------------------------------------------------------- validate

def validate_case(root: Path, log=None) -> list:
    """Validate Case Before Run: the issues found (empty when the case looks valid)."""
    issues = []
    system_dir, constant_dir = root / 'system', root / 'constant'
    if not system_dir.exists():
        issues.append('❌ system/ directory missing')
    if not constant_dir.exists():
        issues.append('❌ constant/ directory missing')
    for fname in ESSENTIAL_FILES:
        if system_dir.exists() and not (system_dir / fname).exists():
            issues.append(f'❌ system/{fname} missing')
    if system_dir.exists():                 # residue of the legacy solver family
        for f in system_dir.iterdir():
            if f.is_file() and f.suffix != '.py':
                try:
                    content = f.read_text(errors='ignore')
                    for kw in LEGACY_KEYWORDS:
                        if kw in content:
                            issues.append(f'⚠️ Legacy keyword "{kw}" found in system/{f.name}')
                except Exception:
                    if log is not None:
                        log.exception('Failed to read file for NextFOAM keyword scan: %s', f)
    return issues


# --------------------------------------------------------------------------- preview

def preview_tree(root: Path) -> list:
    """The preview's tree: ``[{'name', 'path' (case-relative, '' when missing), 'kind'
    ('dir'|'file'|'missing'), 'children'}]`` for 0/, constant/, system/; hidden
    entries and __pycache__ are left out; three levels below each folder."""
    out = []
    for dirname in PREVIEW_DIRS:
        d = root / dirname
        if d.exists() and d.is_dir():
            out.append({'name': dirname + '/', 'path': dirname, 'kind': 'dir', 'children': _children(root, d, 0)})
        else:
            out.append({'name': f'{dirname}/ (missing)', 'path': '', 'kind': 'missing', 'children': []})
    return out


def _children(root, dirpath, depth):
    if depth > PREVIEW_DEPTH:
        return []
    out = []
    try:
        for entry in sorted(dirpath.iterdir(), key=lambda p: (p.is_file(), p.name)):
            if entry.name.startswith('.') or entry.name == '__pycache__':
                continue
            rel = entry.relative_to(root).as_posix()
            if entry.is_file():
                out.append({'name': entry.name, 'path': rel, 'kind': 'file', 'children': []})
            elif entry.is_dir():
                out.append({'name': entry.name + '/', 'path': rel, 'kind': 'dir',
                            'children': _children(root, entry, depth + 1)})
    except PermissionError:
        pass
    return out


def resolve_in_case(root: Path, rel: str) -> Path:
    """``root / rel``, refused when it leaves the case folder."""
    rel = str(rel or '').replace('\\', '/').strip()
    target = (root / rel).resolve()
    base = root.resolve()
    if target != base and base not in target.parents:
        raise CaseToolsInputError('outside_case', f'{rel} is not inside the case folder')
    return target


def preview_text(path: Path) -> str:
    """What the preview shows for a tree entry."""
    if path.is_file():
        try:
            return path.read_text(errors='replace')
        except Exception as e:
            return f'Error reading file: {e}'
    return f'Directory: {path}'

# No console window for background child processes (FoamFlow.exe is a windowed build).
# Imported at the end so the lines cited in planning/DEFECT_REGISTER.md do not move;
# the name is looked up when a launch runs.
from foamflow_core.no_window import no_window_kwargs  # noqa: E402
