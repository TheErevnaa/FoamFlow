#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Version, build number and commit of this FoamFlow. Imports no Qt.

A packaged build carries a generated file, foamflow/_build_info_generated.py,
written by tools/build/build_foamflow.py; when it exists it wins. In a source
checkout the values come from APP_VERSION, BUILD_NUMBER and ``git rev-parse``.
"""

import subprocess
from pathlib import Path

from foamflow_core.no_window import no_window_kwargs

_APP_ROOT = Path(__file__).resolve().parent.parent


def _fromSource():
    version = None
    try:
        # app_properties imports Qt, so read APP_VERSION from its text instead of importing it
        for line in (_APP_ROOT / 'app_properties.py').read_text(encoding='utf-8').splitlines():
            if line.startswith('APP_VERSION'):
                version = line.split('=', 1)[1].strip().strip('\'"')
                break
    except OSError:
        pass

    try:
        build = int((_APP_ROOT / 'BUILD_NUMBER').read_text(encoding='utf-8').strip())
    except (OSError, ValueError):
        build = 0

    commit = None
    try:
        out = subprocess.run(['git', 'rev-parse', 'HEAD'], cwd=_APP_ROOT, capture_output=True, text=True, timeout=5, **no_window_kwargs())
        if out.returncode == 0 and out.stdout.strip():
            commit = out.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        pass

    return version, build, commit, None  # no build time in a source checkout


try:
    from foamflow import _build_info_generated as _generated

    version = _generated.version
    build = _generated.build
    commit = _generated.commit
    built_utc = _generated.built_utc
except ImportError:
    version, build, commit, built_utc = _fromSource()

def __getattr__(name):
    # catalogue_hash: sha256 of the command catalogue, computed when first asked for (it loads the
    # command layer, which imports QtCore); a packaged build carries it in the generated file
    if name != 'catalogue_hash':
        raise AttributeError(f'module {__name__!r} has no attribute {name!r}')
    value = getattr(globals().get('_generated'), 'catalogue_hash', None)
    if value is None:
        from foamflow.commands.catalogue import catalogue_hash as compute
        value = compute()
    globals()['catalogue_hash'] = value
    return value


def versionText():
    return f'Version {version} (build {build})'
