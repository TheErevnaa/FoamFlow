# -*- coding: utf-8 -*-
"""Dedicated vs integrated graphics processor for the 3D view (GH S12-GPU).

Qt-free.  Three parts:

* :func:`enumerateAdapters` lists the machine's display adapters through DXGI
  (``CreateDXGIFactory1`` / ``EnumAdapters1`` / ``GetDesc1`` via ctypes), off the
  GUI thread with a time limit (:func:`enumerateAdaptersBounded`).  Never raises.
* :func:`classifyAdapter` sorts an adapter name or OpenGL renderer string into
  dedicated / integrated / software.
* :func:`decide` is the decision table; :func:`applyDecision` writes or removes
  the per-user Windows graphics preference

      HKCU\\Software\\Microsoft\\DirectX\\UserGpuPreferences
          "<full path of the running exe>" = "GpuPreference=2;"   (2 high performance,
                                                                   1 power saving)

  which Windows applies when the program next starts.  Only HKCU, only the one
  value for the running executable, and it is removed again (only if FoamFlow
  wrote it) when the user chooses "System default".

The ``NvOptimusEnablement`` / ``AmdPowerXpressRequestHighPerformance`` exports
work only when the process EXE exports them.  FoamFlow runs as ``python.exe -m
foamflow.main`` (launch_gui.bat, pixi task ``gui``), so they cannot be used
without a packaged launcher EXE of our own.
"""
from __future__ import annotations

import logging
import os
import re
import sys
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional

logger = logging.getLogger(__name__)

PREF_AUTO = 'auto'              # prefer the dedicated processor
PREF_INTEGRATED = 'integrated'
PREF_SYSTEM = 'system'          # leave it to Windows; remove what FoamFlow wrote
PREFERENCES = (PREF_AUTO, PREF_INTEGRATED, PREF_SYSTEM)
PREF_LABELS = {PREF_AUTO: 'Automatic (prefer dedicated)', PREF_INTEGRATED: 'Integrated',
               PREF_SYSTEM: 'System default'}
DEFAULT_PREFERENCE = PREF_AUTO

KIND_DEDICATED = 'dedicated'
KIND_INTEGRATED = 'integrated'
KIND_SOFTWARE = 'software'
KIND_UNKNOWN = 'unknown'

REG_PATH = r'Software\Microsoft\DirectX\UserGpuPreferences'
VALUE_HIGH = 'GpuPreference=2;'
VALUE_LOW = 'GpuPreference=1;'

ACTION_NONE = 'none'
ACTION_WRITE_HIGH = 'write_high'
ACTION_WRITE_LOW = 'write_low'
ACTION_REMOVE = 'remove'
ACTION_LOG_ONLY = 'log_only'     # would write, but the exe is a shared python.exe

_VENDOR_NVIDIA, _VENDOR_AMD, _VENDOR_INTEL, _VENDOR_MICROSOFT = 0x10DE, 0x1002, 0x8086, 0x1414
_DEDICATED_MEMORY = 512 * 1024 * 1024


@dataclass(frozen=True)
class Adapter:
    name: str
    vendorId: int = 0
    dedicatedMemory: int = 0
    software: bool = False

    @property
    def kind(self) -> str:
        return classifyAdapter(self.name, self.vendorId, self.dedicatedMemory, self.software)


# ---------------------------------------------------------------------- #
# classification (pure)
# ---------------------------------------------------------------------- #
_SOFTWARE = re.compile(r'basic render|gdi generic|llvmpipe|softpipe|swrast|swiftshader|'
                       r'basic display', re.I)
_DEDICATED = re.compile(r'geforce|quadro|tesla|nvidia|\brtx\b|\bgtx\b|radeon\s*(rx|pro|r9|r7|vii|hd)|'
                        r'firepro|instinct|\barc\s*(\(tm\)\s*)?a\d{3}|\barc\s*(\(tm\)\s*)?b\d{3}', re.I)
_INTEGRATED = re.compile(r'intel.*(hd|uhd|iris|xe|arc)\b.*graphics|intel\(r\) graphics|'
                         r'radeon(\(tm\))?\s*(\d{3,4}m\s*)?graphics|radeon\(tm\) vega|vega \d+ graphics|'
                         r'adreno|mali|apple m\d', re.I)


def classifyAdapter(name: str, vendorId: int = 0, dedicatedMemory: int = 0,
                    software: bool = False) -> str:
    """dedicated / integrated / software / unknown for an adapter name or GL_RENDERER."""
    text = (name or '').strip()
    if software or vendorId == _VENDOR_MICROSOFT or _SOFTWARE.search(text):
        return KIND_SOFTWARE
    if _DEDICATED.search(text):
        return KIND_DEDICATED
    if _INTEGRATED.search(text):
        return KIND_INTEGRATED
    if vendorId == _VENDOR_NVIDIA:
        return KIND_DEDICATED
    if vendorId in (_VENDOR_AMD, _VENDOR_INTEL) and dedicatedMemory:
        return KIND_DEDICATED if dedicatedMemory >= _DEDICATED_MEMORY else KIND_INTEGRATED
    return KIND_UNKNOWN


def decide(preference: str, adapters: List[Adapter], exeOwned: bool,
           currentValue: Optional[str], weWrote: Optional[str]) -> str:
    """What to do with the per-user preference of one executable.

    ``currentValue`` is what the registry holds now; ``weWrote`` what FoamFlow
    wrote there earlier (None if nothing).  A value FoamFlow did not write (the
    user's choice in Windows Settings) is never changed or removed.
    """
    preference = preference if preference in PREFERENCES else DEFAULT_PREFERENCE
    ours = weWrote is not None and currentValue == weWrote
    if currentValue is not None and not ours:
        return ACTION_NONE
    kinds = {a.kind for a in adapters}
    if preference == PREF_AUTO and KIND_DEDICATED in kinds:
        target, action = VALUE_HIGH, ACTION_WRITE_HIGH
    elif preference == PREF_INTEGRATED and {KIND_DEDICATED, KIND_INTEGRATED} <= kinds:
        target, action = VALUE_LOW, ACTION_WRITE_LOW
    else:
        # System default, or nothing to choose between (e.g. eGPU undocked): undo ours.
        return ACTION_REMOVE if ours else ACTION_NONE
    if currentValue == target:
        return ACTION_NONE
    if not exeOwned:
        return ACTION_LOG_ONLY
    return action


def adapterSignature(adapters: List[Adapter]) -> str:
    return '|'.join(sorted(f'{a.vendorId:04x}:{a.name}' for a in adapters if a.kind != KIND_SOFTWARE))


# ---------------------------------------------------------------------- #
# the running executable
# ---------------------------------------------------------------------- #
def runningExecutable() -> str:
    return os.path.abspath(sys.executable or '')


def isExeOwned(exe: str, appRoot: Optional[Path] = None, frozen: Optional[bool] = None) -> bool:
    """True when the executable belongs to FoamFlow alone: a packaged (frozen) build, or an
    interpreter inside the FoamFlow folder (its Pixi env).  A shared python.exe (Anaconda,
    system Python) is not ours: a preference on it would change every Python program."""
    if frozen if frozen is not None else getattr(sys, 'frozen', False):
        return True
    if appRoot is None:
        appRoot = Path(__file__).resolve().parents[3]
    try:
        Path(exe).resolve().relative_to(Path(appRoot).resolve())
        return True
    except (ValueError, OSError):
        return False


# ---------------------------------------------------------------------- #
# registry (HKCU only)
# ---------------------------------------------------------------------- #
def readPreference(exe: str) -> Optional[str]:
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, REG_PATH) as key:
            value, _ = winreg.QueryValueEx(key, exe)
            return str(value)
    except (ImportError, OSError):
        return None


def writePreference(exe: str, value: str) -> None:
    import winreg
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, REG_PATH, 0, winreg.KEY_SET_VALUE) as key:
        winreg.SetValueEx(key, exe, 0, winreg.REG_SZ, value)


def removePreference(exe: str) -> None:
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, REG_PATH, 0, winreg.KEY_SET_VALUE) as key:
            winreg.DeleteValue(key, exe)
    except FileNotFoundError:
        pass   # already gone: nothing to undo


def applyDecision(action: str, exe: str) -> bool:
    """Carry out ``action`` for ``exe``.  True when the registry was changed."""
    try:
        if action == ACTION_WRITE_HIGH:
            writePreference(exe, VALUE_HIGH)
        elif action == ACTION_WRITE_LOW:
            writePreference(exe, VALUE_LOW)
        elif action == ACTION_REMOVE:
            removePreference(exe)
        else:
            return False
    except OSError:
        logger.warning('Graphics processor preference could not be changed for %s', exe, exc_info=True)
        return False
    logger.info('Graphics processor preference: %s for %s', action, exe)
    return True


# ---------------------------------------------------------------------- #
# adapter enumeration (DXGI)
# ---------------------------------------------------------------------- #
def enumerateAdapters() -> List[Adapter]:
    """Display adapters from DXGI; [] off Windows or on any failure."""
    if sys.platform != 'win32':
        return []
    try:
        return _dxgiAdapters()
    except Exception:
        logger.warning('Graphics adapter list could not be read', exc_info=True)
        return []


def enumerateAdaptersBounded(timeout: float = 3.0) -> Optional[List[Adapter]]:
    """enumerateAdapters() in a daemon thread; None when it did not finish in time."""
    result = {}

    def run():
        result['adapters'] = enumerateAdapters()
    worker = threading.Thread(target=run, name='gpu-adapters', daemon=True)
    worker.start()
    worker.join(timeout)
    return result.get('adapters')


def _dxgiAdapters() -> List[Adapter]:
    import ctypes
    from ctypes import wintypes

    class GUID(ctypes.Structure):
        _fields_ = [('d1', ctypes.c_uint32), ('d2', ctypes.c_uint16), ('d3', ctypes.c_uint16),
                    ('d4', ctypes.c_ubyte * 8)]

    class LUID(ctypes.Structure):
        _fields_ = [('low', wintypes.DWORD), ('high', wintypes.LONG)]

    class DESC1(ctypes.Structure):
        _fields_ = [('Description', ctypes.c_wchar * 128), ('VendorId', wintypes.UINT),
                    ('DeviceId', wintypes.UINT), ('SubSysId', wintypes.UINT),
                    ('Revision', wintypes.UINT), ('DedicatedVideoMemory', ctypes.c_size_t),
                    ('DedicatedSystemMemory', ctypes.c_size_t), ('SharedSystemMemory', ctypes.c_size_t),
                    ('AdapterLuid', LUID), ('Flags', wintypes.UINT)]

    # IID_IDXGIFactory1 {770aae78-f26f-4dba-a829-253c83d1b387}
    iid = GUID(0x770aae78, 0xf26f, 0x4dba, (ctypes.c_ubyte * 8)(0xa8, 0x29, 0x25, 0x3c, 0x83, 0xd1, 0xb3, 0x87))
    dxgi = ctypes.WinDLL('dxgi')
    factory = ctypes.c_void_p()
    hr = dxgi.CreateDXGIFactory1(ctypes.byref(iid), ctypes.byref(factory))
    if hr != 0 or not factory:
        raise OSError(f'CreateDXGIFactory1 failed: 0x{hr & 0xffffffff:08x}')

    def method(obj, index, *argtypes):
        vtable = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        return ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, *argtypes)(vtable[index])

    release = lambda obj: method(obj, 2)(obj)  # noqa: E731  IUnknown::Release
    adapters = []
    try:
        enum1 = method(factory, 12, wintypes.UINT, ctypes.POINTER(ctypes.c_void_p))  # EnumAdapters1
        index = 0
        while index < 16:
            adapter = ctypes.c_void_p()
            if enum1(factory, index, ctypes.byref(adapter)) != 0:
                break                                  # DXGI_ERROR_NOT_FOUND
            try:
                desc = DESC1()
                if method(adapter, 10, ctypes.POINTER(DESC1))(adapter, ctypes.byref(desc)) == 0:
                    adapters.append(Adapter(desc.Description, desc.VendorId,
                                            int(desc.DedicatedVideoMemory), bool(desc.Flags & 2)))
            finally:
                release(adapter)
            index += 1
    finally:
        release(factory)
    return adapters
