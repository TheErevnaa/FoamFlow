# -*- coding: utf-8 -*-
"""The folders a path parameter may touch.

A path given to an operation through the local API must lie inside one of:

* the folder of the project open in the window (read when the call runs);
* the user's FoamFlow work folder (``AppSettings.casesPath()``);
* the folders added for this launch with ``--api-allow-root DIR``.

The rule (``check``):

1. The value must be an absolute path. Relative paths, device paths
   (``\\\\?\\``, ``\\\\.\\``), alternate data streams (a ``:`` after the drive)
   and NUL characters are refused.
2. The path is resolved first: ``..`` is folded, and every symbolic link and
   junction on the existing part of the path is followed
   (``os.path.realpath``). The roots are resolved the same way.
3. The resolved path must equal a resolved root or lie below it (compared
   case-insensitively on Windows, part by part, so ``C:\\work2`` is not inside
   ``C:\\work``). A UNC path (``\\\\server\\share\\...``) passes only when a root
   is itself on that share.

Which parameters are paths (``check_operation``): the operation's declared
parameter kinds first (``Param.kind`` ``path`` / ``path_out``, see
``Operation.path_params``); an operation that declares no kind on any
parameter falls back to the parameter names in ``PATH_PARAM_NAMES`` and the
suffixes in ``PATH_PARAM_SUFFIXES`` (the older rule, ``check_params``).
Parameters a ``var_kwargs`` operation takes beyond the ones it names are
always judged by name.
"""
from __future__ import annotations

import ntpath
import os
import sys
from pathlib import Path
from typing import Iterable, Optional

PATH_PARAM_NAMES = frozenset({'path', 'paths', 'src', 'dst', 'scratch', 'file', 'filename', 'directory',
                              'folder', 'dir'})
PATH_PARAM_SUFFIXES = ('_path', '_paths', '_file', '_dir', '_directory', '_folder')

_WINDOWS = sys.platform == 'win32'


class PathNotAllowed(Exception):
    """A path parameter outside the allowed folders (or malformed)."""

    def __init__(self, param: str, value: str, reason: str):
        super().__init__(f'{param}: {reason}')
        self.param = param
        self.value = value
        self.reason = reason


def is_path_param(name: str) -> bool:
    name = name.lower()
    return name in PATH_PARAM_NAMES or name.endswith(PATH_PARAM_SUFFIXES)


def _norm(path: str) -> str:
    return os.path.normcase(path) if _WINDOWS else path


def resolve(value) -> str:
    """The absolute, symlink- and junction-free form of ``value`` (the
    existing part is followed; a missing tail is kept as written)."""
    return os.path.realpath(os.path.abspath(os.fspath(value)))


def _malformed(text: str) -> Optional[str]:
    if '\x00' in text:
        return 'the path holds a NUL character'
    if _WINDOWS:
        if text.startswith(('\\\\?\\', '\\\\.\\', '//?/', '//./')):
            return 'device paths are not accepted'
        drive, rest = ntpath.splitdrive(text)
        if ':' in rest:
            return 'alternate data streams are not accepted'
        if not drive:
            return 'the path must be absolute (with a drive or a UNC share)'
        if not drive.startswith(('\\\\', '//')) and not rest.startswith(('\\', '/')):
            return 'the path must be absolute'
    elif not text.startswith('/'):
        return 'the path must be absolute'
    return None


def inside(candidate: str, root: str) -> bool:
    """Both already resolved."""
    c, r = _norm(candidate), _norm(root)
    try:
        return os.path.commonpath([c, r]) == r
    except ValueError:                  # different drives, or a UNC path against a drive path
        return False


class AllowRoots:
    """The roots for one launch. ``case_folder`` is a callable answering the
    open project's folder (or None) at the time of the check."""

    def __init__(self, extra: Iterable = (), *, case_folder=None, work_folders=None):
        self.extra = tuple(Path(p) for p in extra)
        self._case_folder = case_folder or _open_project_folder
        self._work_folders = work_folders or _work_folders

    def roots(self) -> list:
        out = []
        candidates = list(self.extra) + list(self._work_folders())
        case = self._case_folder()
        if case:
            candidates.insert(0, case)
        for root in candidates:
            try:
                resolved = resolve(root)
            except (OSError, ValueError):
                continue
            if resolved not in out:
                out.append(resolved)
        return out

    def check(self, param: str, value) -> str:
        """The resolved path, or raise ``PathNotAllowed``."""
        if not isinstance(value, (str, os.PathLike)):
            raise PathNotAllowed(param, repr(value), 'a path must be a string')
        text = os.fspath(value)
        reason = _malformed(text)
        if reason:
            raise PathNotAllowed(param, text, reason)
        try:
            resolved = resolve(text)
        except (OSError, ValueError) as error:
            raise PathNotAllowed(param, text, f'the path cannot be resolved ({type(error).__name__})') from None
        if not any(inside(resolved, root) for root in self.roots()):
            raise PathNotAllowed(param, text, 'the path is outside the folders the local API may use')
        return resolved

    def check_params(self, params: dict) -> None:
        """Check every path parameter of one call (lists of paths too), by name."""
        for name, value in (params or {}).items():
            if not is_path_param(name) or value is None:
                continue
            self._check_value(name, value)

    def _check_value(self, name: str, value) -> None:
        for item in (value if isinstance(value, (list, tuple)) else [value]):
            self.check(name, item)

    def check_operation(self, op, params: dict) -> None:
        """Check the path parameters of one call of ``op`` (a command-layer
        ``Operation``): its declared kinds first, the name rule only when it
        declares none, and the name rule for parameters it does not name."""
        path_params = getattr(op, 'path_params', None)
        if path_params is None:
            return self.check_params(params)
        names, _declared = path_params()
        named = {p.name for p in getattr(op, 'params', ())}
        for name, value in (params or {}).items():
            if value is None:
                continue
            if name in names or (name not in named and is_path_param(name)):
                self._check_value(name, value)
        # Paths declared inside object / list parameters ("x-kind" in the parameter's schema).
        nested = getattr(op, 'nested_path_values', None)
        for place, value in (nested(params) if nested is not None else ()):
            self.check(place, value)


def _open_project_folder() -> Optional[Path]:
    """The open project's folder, read without importing the project module."""
    mod = sys.modules.get('foamflow.coredb.project')
    instance = getattr(getattr(mod, 'Project', None), '_instance', None) if mod else None
    if instance is None:
        return None
    try:
        path = instance.path
        return Path(path() if callable(path) else path)
    except Exception:                    # noqa: BLE001 - no folder means no root
        return None


def _work_folders() -> list:
    try:
        from foamflow.coredb.app_settings import AppSettings
        cases = AppSettings.casesPath()
        return [Path(cases)] if cases else []
    except Exception:                    # noqa: BLE001
        return []


__all__ = ['AllowRoots', 'PathNotAllowed', 'is_path_param', 'resolve', 'inside', 'PATH_PARAM_NAMES',
           'PATH_PARAM_SUFFIXES']
