#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Entry point of the packaged FoamFlow (FoamFlow.exe), built by tools/build/foamflow.spec.

In a source checkout FoamFlow starts with ``python -m foamflow.main``; this file is
only the frozen program's first module. It does four things before the app runs:

1. Standard streams. The exe is windowed (no console), so PyInstaller leaves
   ``sys.stdout``/``sys.stderr`` as None. When the process was started with real
   handles (a pipe, a file) they are reopened, so a parent that reads them (the
   start-up viewport probe, a smoke test) still gets the output.
2. ``FoamFlow.exe -c <code> [args]`` and ``FoamFlow.exe -m <module> [args]`` act as
   the interpreter would. FoamFlow starts helpers as ``sys.executable -c`` (the
   A5-06 viewport probe) and ``sys.executable -m`` (the remesh run controller); in
   the packaged program ``sys.executable`` is this exe.
3. ``FoamFlow.exe --version`` prints ``FoamFlow <version> (build <n>)`` and exits.
4. ``FOAMFLOW_PACKAGE_SMOKE=<seconds>`` (build check only): once the main window is
   shown, print its title and the version, close it and quit; give up after
   <seconds>. Used by build_foamflow.py --smoke.
"""

import os
import sys

if not getattr(sys, 'frozen', False):
    # Run from source (tests): the app folder, two levels up, holds the packages.
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))


def _reopenStandardStreams():
    if sys.platform != 'win32':
        return
    try:
        import ctypes
        import msvcrt
        kernel32 = ctypes.windll.kernel32
        kernel32.GetStdHandle.restype = ctypes.c_void_p
        for name, handleId in (('stdout', -11), ('stderr', -12)):
            if getattr(sys, name) is not None:
                continue
            handle = kernel32.GetStdHandle(handleId)
            if handle in (None, 0, ctypes.c_void_p(-1).value):
                continue
            try:
                fd = msvcrt.open_osfhandle(handle, os.O_WRONLY)
                setattr(sys, name, open(fd, 'w', encoding='utf-8', errors='replace', buffering=1))
            except OSError:
                pass
    except Exception:
        pass


def _actAsInterpreter(argv):
    """``-c code`` / ``-m module``: run it as python would, then exit. None when not asked."""
    if len(argv) >= 3 and argv[1] == '-c':
        code = argv[2]
        sys.argv = ['-c'] + argv[3:]
        namespace = {'__name__': '__main__', '__builtins__': __builtins__}
        exec(compile(code, '<string>', 'exec'), namespace)
        return 0
    if len(argv) >= 3 and argv[1] == '-m':
        import runpy
        sys.argv = [argv[2]] + argv[3:]
        runpy.run_module(argv[2], run_name='__main__', alter_sys=True)
        return 0
    return None


def _printVersion():
    from foamflow import build_info
    print(f'FoamFlow {build_info.version} (build {build_info.build})', flush=True)
    return 0


def _installSmoke(limitSeconds):
    """Wrap qasync.run so the coroutine FoamFlow starts also runs the smoke check."""
    import asyncio
    import qasync

    originalRun = qasync.run

    async def smoke():
        from PySide6.QtWidgets import QApplication, QMainWindow
        from foamflow import build_info
        loop = asyncio.get_running_loop()
        deadline = loop.time() + limitSeconds
        window = None
        while loop.time() < deadline:
            await asyncio.sleep(0.5)
            shown = [w for w in QApplication.topLevelWidgets() if isinstance(w, QMainWindow) and w.isVisible()]
            if shown:
                window = shown[0]
                break
        if window is None:
            print('SMOKE FAIL: no main window within %s s' % limitSeconds, flush=True)
            os._exit(4)
        await asyncio.sleep(2.0)    # let the start finish settling (temp project, panels)
        print(f'SMOKE window={window.windowTitle()!r} version={build_info.version} '
              f'build={build_info.build}', flush=True)
        window.close()
        # The fresh temp project asks whether to save it: answer Discard (the temp
        # folder is removed), then FoamFlow must quit by itself.
        from PySide6.QtWidgets import QMessageBox
        for _ in range(80):
            await asyncio.sleep(0.25)
            for box in [w for w in QApplication.topLevelWidgets() if isinstance(w, QMessageBox) and w.isVisible()]:
                discard = box.button(QMessageBox.StandardButton.Discard)
                print(f'SMOKE answered {box.windowTitle()!r} ({box.text()[:200]!r}) with '
                      f'{"Discard" if discard is not None else "close"}', flush=True)
                discard.click() if discard is not None else box.reject()
            if not any(w.isVisible() for w in QApplication.topLevelWidgets()):
                break
        left = [f'{type(w).__name__}:{w.windowTitle()!r}' for w in QApplication.topLevelWidgets() if w.isVisible()]
        print(f'SMOKE closed remaining={left}', flush=True)
        await asyncio.sleep(30)     # FoamFlow quits on its own; still here means it did not
        print('SMOKE FAIL: still running 30 s after the window closed', flush=True)
        os._exit(5)

    def run(coroutine, *args, **kwargs):
        async def both():
            task = asyncio.ensure_future(smoke())
            try:
                await coroutine
            finally:
                if not task.done():
                    task.cancel()
        return originalRun(both(), *args, **kwargs)

    qasync.run = run


def main():
    _reopenStandardStreams()
    argv = list(sys.argv)
    code = _actAsInterpreter(argv)
    if code is not None:
        return code
    if '--version' in argv[1:]:
        return _printVersion()
    smoke = os.environ.get('FOAMFLOW_PACKAGE_SMOKE', '').strip()
    if smoke:
        _installSmoke(float(smoke))
    from foamflow.main import main as foamflowMain
    return foamflowMain()


def _reportFailure():
    """An import failure before FoamFlow's own handlers exist: write the traceback
    to stderr, or when there is none to %LOCALAPPDATA%/FoamFlow/startup_error.log,
    and exit. Left unhandled, the windowed bootloader shows a modal box that an
    unattended start (the smoke check, a host) would wait on for ever."""
    import traceback
    text = traceback.format_exc()
    if sys.stderr is not None:
        sys.stderr.write(text)
        sys.stderr.flush()
        return
    try:
        from pathlib import Path
        folder = Path(os.environ.get('LOCALAPPDATA') or Path.home()) / 'FoamFlow'
        folder.mkdir(parents=True, exist_ok=True)
        (folder / 'startup_error.log').write_text(text, encoding='utf-8')
    except OSError:
        pass


if __name__ == '__main__':
    try:
        code = main()
    except SystemExit:
        raise
    except BaseException:
        _reportFailure()
        code = 1
    sys.exit(code)
