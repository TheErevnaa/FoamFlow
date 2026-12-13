"""Python's cyclic garbage collector runs only on the GUI thread.

Why (FF-0742, census 2026-11-29): with automatic collection on, a collection
starts in whichever thread happens to allocate. When that is a worker thread
(an ``asyncio.to_thread`` job such as the remesh eligibility analysis, or a
QThread), the collector frees Python-owned Qt widgets there. ``QObject``'s
destructor takes Qt's internal mutex and then asks for the GIL
(``Sbk_GetPyOverride`` -> ``PyGILState_Ensure``), while the GUI thread, holding
the GIL inside a Python event filter, waits for that same mutex
(``runDeletionInMainThread`` -> ``~QObject`` -> ``QBasicMutex::lockInternal``).
Neither thread moves: the process sits idle forever. When the timing is
different the off-thread destruction corrupts instead of deadlocking (access
violations), and Qt warns "QBasicTimer::start: Timers cannot be started from
another thread". The native stacks are in
``_logs/HANDOVER_2026-11-29_row_diag.md``.

The fix is the usual one for PySide/PyQt applications: switch automatic
collection off and run it from a timer on the GUI thread, using the same
generation thresholds Python would have used, so every Qt wrapper the
collector frees is freed on the thread that owns it. Reference counting is
untouched; only cycles wait for the next tick.
"""
from __future__ import annotations

import gc
import time

from PySide6.QtCore import QCoreApplication, QObject, QThread, QTimer

#: Tick of the GUI-thread collector, in ms.
TICK_MS = 500
#: A full collection at least this often (s), so old cycles cannot pile up
#: whatever the generation counters say.
FULL_EVERY_S = 60.0


class GuiThreadGc(QObject):
    """Owns the timer that runs the cyclic collector on the GUI thread."""

    def __init__(self, parent: QObject | None = None, tickMs: int = TICK_MS):
        super().__init__(parent)
        self._threshold = gc.get_threshold()
        self._lastFull = time.monotonic()
        gc.disable()
        self._timer = QTimer(self)
        self._timer.setInterval(tickMs)
        self._timer.timeout.connect(self.tick)
        self._timer.start()

    def tick(self) -> int | None:
        """Collect the generation Python would have collected; return it (None = nothing due)."""
        now = time.monotonic()
        if now - self._lastFull >= FULL_EVERY_S:
            self._lastFull = now
            gc.collect()
            return 2
        t = tuple(self._threshold) + (0, 0, 0)
        c = tuple(gc.get_count()) + (0, 0, 0)
        if not t[0] or c[0] <= t[0]:
            return None
        gen = 0
        if t[1] and c[1] > t[1]:
            gen = 1
            if t[2] and c[2] > t[2]:
                gen = 2
        gc.collect(gen)
        return gen

    def stop(self) -> None:
        """Stop the timer and give collection back to Python."""
        self._timer.stop()
        gc.enable()


def installGuiThreadGc(application: QCoreApplication | None = None) -> GuiThreadGc | None:
    """Install the GUI-thread collector once per application (idempotent).

    Must be called on the GUI thread, after the QApplication exists.
    """
    application = application or QCoreApplication.instance()
    if application is None:
        raise RuntimeError('installGuiThreadGc needs a QApplication')
    if not isinstance(application, QCoreApplication):
        return None   # a stand-in (a test's mock): there is no Qt event loop to collect on
    if QThread.currentThread() is not application.thread():
        raise RuntimeError('installGuiThreadGc must be called on the GUI thread')
    existing = getattr(application, '_foamflowGuiThreadGc', None)
    if existing is not None:
        return existing
    guard = GuiThreadGc(application)
    application._foamflowGuiThreadGc = guard
    return guard
