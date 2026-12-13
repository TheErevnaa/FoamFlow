# -*- coding: utf-8 -*-
"""FF-0468: the one refusal notice of the main window.

A control of the window that runs its action as an operation (a routed button,
field or menu entry) can be refused: the operation states why and what makes
it accepted.  Every such refusal is handed to ``commands.shell.host.refused``,
which calls the ``refusal_notice`` provider attached here; the text goes to the
main window's toast and its Notifications list (``results_notice.tell``: the
status bar when there is no toast, the log when there is no window).

The same refusal repeated at once (a spin box sending one value per step) is
told once.
"""
from __future__ import annotations

import time

REPEAT_SECONDS = 2.0


def refusalText(op: str, error: dict) -> str:
    """'Not done: <why>' from an operation's error object."""
    error = dict(error or {})
    message = str(error.get('message') or '').strip()
    if not message:
        details = error.get('details') or {}
        message = str(details.get('reason') or error.get('code') or op).replace('_', ' ')
    return f'Not done: {message}'


class RefusalNoticeHost:
    """The ``refusal_notice`` provider of ``commands.shell.host``."""

    def __init__(self):
        self._last = ('', 0.0)

    def alive(self) -> bool:
        return True

    def tell(self, op: str, error: dict) -> bool:
        text = refusalText(op, error)
        now = time.monotonic()
        last, at = self._last
        if text == last and now - at < REPEAT_SECONDS:
            return False
        self._last = (text, now)
        from foamflow.view.results.graphics import results_notice
        return bool(results_notice.tell(text))


_host = RefusalNoticeHost()


def attach() -> RefusalNoticeHost:
    """Called once the main window exists (window_host.attach)."""
    from foamflow.commands.shell import host
    host.attach('refusal_notice', _host)
    return _host
