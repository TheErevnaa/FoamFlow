# -*- coding: utf-8 -*-
"""LOOK-19: a non-blocking "it worked" notice.

Use it for messages that need no decision ("Saved", "Import complete"). Errors
and questions stay modal.

The text goes to the main window's existing toast (the status-bar message of
the shell status widgets) and to its Notifications list, so it can be read
again later. Without a main window (a dialog opened on its own, tests) it
falls back to a modal information box, so the message is never lost.
"""

from __future__ import annotations

import logging
from typing import Optional

from PySide6.QtWidgets import QMessageBox, QWidget

logger = logging.getLogger(__name__)

TOAST_MSEC = 6000


def _statusWidgets():
    try:
        from foamflow.app import app
        window = app.window
    except Exception:
        logger.debug('notice: no application window', exc_info=True)
        return None
    return getattr(window, '_statusWidgets', None) if window is not None else None


def showNotice(parent: Optional[QWidget], title: str, text: str) -> bool:
    """Tell the user something finished. Returns True when it was shown as a
    toast, False when it fell back to a modal box."""
    message = ' '.join(str(text).split())
    statusWidgets = _statusWidgets()
    showToast = getattr(statusWidgets, 'showToast', None)
    if callable(showToast):
        try:
            showToast(message, TOAST_MSEC)
            notify = getattr(statusWidgets, 'notify', None)
            if callable(notify):
                notify('{0}: {1}'.format(title, message) if title else message)
            return True
        except Exception:
            logger.warning('notice: toast failed, showing a box instead', exc_info=True)
    QMessageBox.information(parent, title, str(text))
    return False
