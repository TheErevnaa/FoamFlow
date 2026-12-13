#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""One-shot, non-modal results notices (W1-B)."""
from __future__ import annotations

import logging
import threading as _threading

logger = logging.getLogger(__name__)


def _statusBar(widget):
    window = widget.window() if widget is not None else None
    for candidate in (window, _appWindow()):
        bar = getattr(candidate, 'statusBar', None)
        if callable(bar):
            try:
                return bar()
            except RuntimeError:
                continue
    return None


def _appWindow():
    try:
        from foamflow.app import app
        return getattr(app, 'window', None)
    except Exception:
        return None


def showDecomposedOnlyNotice(widget, root) -> bool:
    """Tell the user, once per case root, that only processor results exist.

    The reader shows them directly (the decomposed source of the results
    context), so this is information, not a blocker: a status-bar message
    instead of the modal the page used to raise on every show."""
    from foamflow.services.results.results_service import ResultsService
    if not ResultsService.instance().notice_once(('decomposed-only', str(root))):
        return False
    text = widget.tr('Only decomposed (processor*) results were found; they are shown '
                     'directly. Use Parallel Environment > Reconstruct to merge them.')
    logger.warning('results: %s (%s)', text, root)
    bar = _statusBar(widget)
    if bar is not None:
        bar.showMessage(text, 15000)
    return True


def showCollatedNotice(widget, root) -> bool:
    """FA-A55-8: a collated run (fileHandler collated) keeps its decomposed fields in
    ``processors<N>/``; the time scan does not read them, so say so once per case
    (OpenFOAM 13 fileOperation.C:70, processorsBaseDir "processors")."""
    from foamflow.services.results.results_service import ResultsService
    collated = ResultsService.collated_processor_dirs(root)
    if not collated:
        return False
    if not ResultsService.instance().notice_once(('collated', str(root))):
        return False
    return tell(widget.tr('Collated parallel layout ({0}): reconstruct the case (Parallel '
                          'Environment > Reconstruct) to see these results.').format(collated[0]),
                widget)


def tell(text: str, widget=None) -> bool:
    """A non-modal message about an action that did not happen (A5-05, T3-33):
    the main window's toast and Notifications list, else its status bar, else
    the log only.  Never a modal box: these come from background saves.
    Returns True when the user was shown it."""
    message = ' '.join(str(text).split())
    logger.warning('results: %s', message)
    try:
        from foamflow.view.widgets import notice
        widgets = notice._statusWidgets()
        showToast = getattr(widgets, 'showToast', None)
        if callable(showToast):
            showToast(message, notice.TOAST_MSEC)
            notify = getattr(widgets, 'notify', None)
            if callable(notify):
                notify(message)
            return True
        bar = _statusBar(widget)
        if bar is not None:
            bar.showMessage(message, notice.TOAST_MSEC)
            return True
    except Exception:   # noqa: BLE001 - the message is already in the log
        logger.debug('results notice not shown', exc_info=True)
    return False


# FF-0746: a notice raised in a worker thread (the display control's VTK
# pipeline runs under vtk_run_in_thread) must not touch the toast, the
# Notifications menu or the status bar there: those are Qt widgets. The text
# is handed to a relay object that lives on the GUI thread, which calls
# ``tell`` there.
_relayObject = None
_relayLock = _threading.Lock()


def _relay():
    global _relayObject
    with _relayLock:
        if _relayObject is None:
            from PySide6.QtCore import QCoreApplication, QObject, Signal, Slot

            class _NoticeRelay(QObject):
                told = Signal(str)

                @Slot(str)
                def show(self, text):
                    tell(text)

            relay = _NoticeRelay()
            relay.moveToThread(QCoreApplication.instance().thread())
            relay.told.connect(relay.show)      # queued when emitted off the GUI thread
            _relayObject = relay
        return _relayObject


def tellFromAnyThread(text: str, widget=None) -> bool:
    """``tell`` from any thread: on the GUI thread it is ``tell``; from a
    worker the notice is queued to the GUI thread (``widget`` is then not
    used: a widget is not read off its thread). Returns True when shown or
    queued."""
    from PySide6.QtCore import QCoreApplication
    if QCoreApplication.instance() is None or _threading.current_thread() is _threading.main_thread():
        return tell(text, widget)
    _relay().told.emit(str(text))
    return True


_toldOnce: set = set()


def tellOnce(text: str, widget=None) -> bool:
    """FA-A66-5: one notice per message (a list that fails to read fails on every refresh)."""
    if text in _toldOnce:
        return False
    _toldOnce.add(text)
    return tell(text, widget)


def notSaved(reason, widget=None) -> bool:
    """'Not saved: <reason>' (A5-05)."""
    return tell(f'Not saved: {str(reason).strip() or "unknown error"}', widget)
