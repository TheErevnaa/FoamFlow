# -*- coding: utf-8 -*-
"""A5-05: tell the user a Results save failed ("Not saved: <reason>").

The text goes through the shared notice helper (the main window's toast and
Notifications list); the caller keeps its own log line."""
from __future__ import annotations

import logging

logger = logging.getLogger(__name__)


def notSavedText(exc: BaseException) -> str:
    reason = ' '.join(str(exc).split()) or type(exc).__name__
    return f'Not saved: {reason}'


def showNotSaved(parent, exc: BaseException) -> None:
    """Show "Not saved: <reason>" without blocking; never raises."""
    try:
        from foamflow.view.widgets.notice import showNotice
        showNotice(parent, 'Results', notSavedText(exc))
    except Exception:
        logger.warning('could not show the "not saved" notice', exc_info=True)
