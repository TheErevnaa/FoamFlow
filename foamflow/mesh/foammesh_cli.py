# -*- coding: utf-8 -*-
"""The command line of FoamFlow.exe with a FoamMesh file (HO3 G2, G8).

``FoamFlow.exe [<project>] [<file>.foammesh]``: the project argument works as before;
a ``.foammesh`` beside it (before or after) is imported once the project is open. With
a .foammesh and no project, FoamFlow asks where to create the project, then imports
(foamflow/view/main_window/foammesh_open.py).

Pure: no Qt. The file waiting for the window is held here (``setPending`` /
``takePending``) until the opened project's window takes it.
"""
from __future__ import annotations

from pathlib import Path
from typing import Optional, Sequence, Tuple

from foamflow.mesh.foammesh_import import isFoamMeshPath

_pending: Optional[Path] = None


def startArguments(argv: Sequence[str]) -> Tuple[Optional[Path], Optional[Path]]:
    """``(project, foammesh)`` from ``sys.argv``: the first .foammesh is the file to import, the first
    other argument the project (as before: without a .foammesh, ``argv[1]`` is the project)."""
    project = foammesh = None
    for arg in list(argv or [])[1:]:
        if not arg:
            continue
        if isFoamMeshPath(arg):
            if foammesh is None:
                foammesh = Path(arg)
        elif project is None:
            project = Path(arg)
    return project, foammesh


def setPending(path) -> None:
    global _pending
    _pending = Path(path) if path is not None else None


def takePending() -> Optional[Path]:
    """The .foammesh waiting for the opened project's window (once), or None."""
    global _pending
    path, _pending = _pending, None
    return path


def pending() -> Optional[Path]:
    return _pending
