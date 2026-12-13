# -*- mode: python ; coding: utf-8 -*-
"""One-folder PyInstaller definition for FoamFlow (Windows), on FoamMesh's model.

Run through tools/build/build_foamflow.py --package (it writes the generated build
info first and passes --distpath/--workpath outside the checkout):

    pixi run -e package python tools/build/build_foamflow.py --package --dist <folder>

The result is <dist>/FoamFlow/FoamFlow.exe with everything beside it
(contents_directory '.'), so foamflow_core.app_path.APP_PATH (the exe's folder)
is also where the packages' data files are.
"""
import sys
from pathlib import Path

SPEC_LOCATION = Path(SPECPATH).resolve()
SPEC_DIR = SPEC_LOCATION if SPEC_LOCATION.is_dir() else SPEC_LOCATION.parent
ROOT = SPEC_DIR.parent.parent                       # the app folder (FoamFlow_V1.0)
ENTRY = SPEC_DIR / 'foamflow_entry.py'
ICON_ICO = ROOT / 'resources' / 'foamflow_icon.ico'

# The packages the app imports at run time (as scripts/publish_export.py EXPORT_TREES).
PACKAGES = ('foamflow', 'foamflow_core', 'widgets', 'analytics', 'resources', 'PyFoam')
TOP_MODULES = ('app_properties', 'resource_rc')
# Never shipped: the in-package tests and byte-code.
SKIP_DIRS = {'__pycache__', 'test', 'tests', '_archive'}
# Packages whose .py source also ships beside the frozen modules: the command layer
# reads operation schemas from source (foamflow/commands/adapters/_introspect.py
# parses the module file, it never imports it), so without the file a Save failed
# with FileNotFoundError (results_api/types.py) in the first packaged build.
SOURCE_PACKAGES = ('foamflow', 'foamflow_core', 'widgets', 'analytics')
BYTECODE_SUFFIXES = frozenset({'.pyc', '.pyo'})

GENERATED = ROOT / 'foamflow' / '_build_info_generated.py'
if not GENERATED.is_file():
    raise SystemExit(f'{GENERATED} is missing: run build_foamflow.py --package (it writes it first)')
if not (ROOT / 'resource_rc.py').is_file():
    raise SystemExit('resource_rc.py is missing: run convertUi.py first (build_foamflow.py --package does)')


def _skipped(path, base):
    return any(part in SKIP_DIRS for part in path.relative_to(base).parts[:-1])


def data_files(package):
    """Every data file of a package (and its .py source for SOURCE_PACKAGES), at the same relative place.

    Listed one by one (not as a directory) so __pycache__ and tests stay out,
    as FoamMesh's spec does for the same reason."""
    base = ROOT / package
    collected = []
    for path in sorted(base.rglob('*')):
        if not path.is_file() or path.suffix in BYTECODE_SUFFIXES:
            continue
        if path.suffix == '.py' and package not in SOURCE_PACKAGES:
            continue
        if _skipped(path, ROOT):
            continue
        collected.append((str(path), str(path.parent.relative_to(ROOT))))
    return collected


def modules(package):
    """Every module of a package by name. FoamFlow imports many lazily (by
    string, inside functions, through registries), so static analysis alone
    misses some; listing them all is what makes the package complete."""
    names = []
    for path in sorted((ROOT / package).rglob('*.py')):
        if _skipped(path, ROOT):
            continue
        parts = list(path.relative_to(ROOT).with_suffix('').parts)
        if parts[-1] == '__init__':
            parts = parts[:-1]
        names.append('.'.join(parts))
    return names


datas = [(str(ROOT / name), '.') for name in ('LICENSE', 'NOTICE', 'BUILD_NUMBER', 'icon.png',
                                              'icon_FOAM.png', 'white_logo.png')]
datas.append((str(ROOT / 'docs'), 'docs'))
hiddenimports = list(TOP_MODULES)
for package in PACKAGES:
    datas += data_files(package)
    hiddenimports += modules(package)
hiddenimports += [
    # VTK creates these backends through factories.
    'vtkmodules.vtkRenderingOpenGL2', 'vtkmodules.vtkInteractionStyle',
    'vtkmodules.vtkRenderingFreeType', 'vtkmodules.vtkRenderingVolumeOpenGL2',
    'vtkmodules.qt.QVTKRenderWindowInteractor',
    'PySide6.QtSvg', 'PySide6QtAds',
]

a = Analysis(
    [str(ENTRY)],
    pathex=[str(ROOT)],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['PyQt5', 'PyQt6', 'IPython', 'pytest', 'sphinx', 'torch', 'tkinter',
              'foamflow.test', 'notebook', 'jupyter_client', 'ipykernel'],
    noarchive=False,
)
# PySide6 6.11+ (PyPI) links Windows' own unversioned icuuc.dll; the Pixi env's
# conda-forge icuuc.dll must not shadow it beside the exe (as FoamMesh's spec;
# foamflow/_win_icu.py loads System32's before Qt).
if sys.platform == 'win32':
    a.binaries = [entry for entry in a.binaries if Path(entry[0]).name.lower() != 'icuuc.dll']

pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='FoamFlow',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,                       # no UPX: antivirus noise and loader faults (FoamMesh CR10)
    console=False,
    icon=str(ICON_ICO) if sys.platform == 'win32' else None,
    contents_directory='.',
)
bundle = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, upx_exclude=[], name='FoamFlow')
