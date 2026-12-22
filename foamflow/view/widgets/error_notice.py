#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""Non-modal notice for an unhandled error (GH S1, STB-07).

Only one notice exists at a time. A new error while it is open replaces its text and
counts the errors, so notices never stack.
"""

from pathlib import Path
from typing import Optional

from PySide6.QtCore import QEvent, QObject, Qt, QUrl
from PySide6.QtGui import QDesktopServices, QGuiApplication
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QLabel, QPushButton, QVBoxLayout

_MAX_SUMMARY = 300

_notice: Optional['ErrorNotice'] = None


class ErrorNotice(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(self.tr('FoamFlow error'))
        self.setModal(False)
        self.setWindowModality(Qt.WindowModality.NonModal)

        self._report = ''
        self._logDir = None
        self._count = 0

        self._message = QLabel(self)
        self._message.setWordWrap(True)
        self._message.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)

        buttons = QDialogButtonBox(self)
        self._copyButton = QPushButton(self.tr('Copy report'), self)
        self._openButton = QPushButton(self.tr('Open log folder'), self)
        buttons.addButton(self._copyButton, QDialogButtonBox.ButtonRole.ActionRole)
        buttons.addButton(self._openButton, QDialogButtonBox.ButtonRole.ActionRole)
        buttons.addButton(QDialogButtonBox.StandardButton.Close)

        layout = QVBoxLayout(self)
        layout.addWidget(self._message)
        layout.addWidget(buttons)

        self._copyButton.clicked.connect(self._copyReport)
        self._openButton.clicked.connect(self._openLogFolder)
        buttons.rejected.connect(self.close)

    def setError(self, summary: str, report: str, logDir: Path):
        self._count += 1
        self._report = report
        self._logDir = logDir
        if len(summary) > _MAX_SUMMARY:
            summary = summary[:_MAX_SUMMARY] + '...'
        text = self.tr('Something went wrong, but FoamFlow is still running.\n\n{0}\n\n'
                       'Save your work. The details are in the log.').format(summary)
        if self._count > 1:
            text += '\n\n' + self.tr('{0} errors since this notice opened.').format(self._count)
        self._message.setText(text)

    def report(self) -> str:
        return self._report

    def closeEvent(self, event):
        self._count = 0
        super().closeEvent(event)

    def _copyReport(self):
        QGuiApplication.clipboard().setText(self._report)

    def _openLogFolder(self):
        if self._logDir is not None:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self._logDir)))


def showErrorNotice(summary: str, report: str, logDir: Path) -> ErrorNotice:
    """Show the single notice, or update it if it is already open. Call on the GUI thread."""
    global _notice
    if _notice is None:
        # No parent: a window that closes must not take the notice with it.
        _notice = ErrorNotice()
    _notice.setError(summary, report, logDir)
    _notice.show()
    _stayInFront(_notice)
    _notice.raise_()
    return _notice


def currentNotice() -> Optional[ErrorNotice]:
    return _notice


# --- App API (agent WID): the notice's buttons as the widgets.error_notice operations ----
class ErrorNoticeCommandHost:
    """The single error notice, for the widgets.error_notice operations. Plain values in
    and out; no notice shown yet is precondition_failed no_notice."""

    def alive(self) -> bool:
        return True

    def owns(self, obj) -> bool:
        return obj is not None and obj is currentNotice()

    def _notice(self) -> 'ErrorNotice':
        from foamflow.commands.errors import PreconditionFailed
        notice = currentNotice()
        if notice is None:
            raise PreconditionFailed('no error notice has been shown', reason='no_notice')
        return notice

    def state(self) -> dict:
        n = self._notice()
        return {'open': bool(n.isVisible()), 'message': n._message.text(), 'report': n.report(),
                'log_folder': None if n._logDir is None else str(n._logDir), 'errors': int(n._count)}

    def copyReport(self) -> dict:
        n = self._notice()
        n._copyReportLocal()
        return {'copied': True, 'report': n.report()}

    def openLogFolder(self, open: bool = True) -> dict:   # noqa: A002 (the parameter's name)
        n = self._notice()
        if n._logDir is None:
            from foamflow.commands.errors import PreconditionFailed
            raise PreconditionFailed('the error has no log folder', reason='no_log_folder')
        if open:
            n._openLogFolderLocal()
        return {'log_folder': str(n._logDir), 'opened': bool(open)}


_noticeHost = ErrorNoticeCommandHost()


def _viaNotice(notice, op, params, local):
    from foamflow.commands.shell import host
    import logging
    if host.attached('error_notice') is None:
        host.attach('error_notice', _noticeHost)
    return host.via('error_notice', op, params, local, owner=notice, log=logging.getLogger(__name__))


def _copyReport(self):
    _viaNotice(self, 'widgets.error_notice.copy_report', {}, self._copyReportLocal)


def _openLogFolder(self):
    _viaNotice(self, 'widgets.error_notice.open_log_folder', {'open': True}, self._openLogFolderLocal)


for _slot, _new in (('_copyReport', _copyReport), ('_openLogFolder', _openLogFolder)):
    _old = getattr(ErrorNotice, _slot)
    setattr(ErrorNotice, _slot + 'Local', _old)
    _new.__name__ = _slot
    _new.__qualname__ = 'ErrorNotice.' + _slot
    _new.__wrapped__ = _old
    setattr(ErrorNotice, _slot, _new)
del _slot, _new, _old


def _attachNoticeHost():
    from foamflow.commands.shell import host
    host.attach('error_notice', _noticeHost)


_attachNoticeHost()


# ---------------------------------------------------------------------------
# FF-0417 (owner's yes 2026-11-20): with no log folder, "Open log folder" is
# disabled and its tooltip says why (it did nothing when clicked).  The routed
# refusal no_log_folder of widgets.error_notice.open_log_folder stays for API
# callers.  Appended: the lines above are register-cited (FF-H712).
def openLogFolderTip(notice, logDir) -> str:
    if logDir is None:
        return notice.tr('This error has no log folder: the log was not written to a file, so the '
                         'details are only in the report. Use Copy report to keep them.')
    return notice.tr('Open the folder holding foamflow.log and crash.log ({0}).').format(str(logDir))


_setErrorButtonAlwaysOn = ErrorNotice.setError


def _setErrorShowingLogFolder(self, summary: str, report: str, logDir: Path):
    _setErrorButtonAlwaysOn(self, summary, report, logDir)
    self._openButton.setEnabled(self._logDir is not None)
    self._openButton.setToolTip(openLogFolderTip(self, self._logDir))


_setErrorShowingLogFolder.__name__ = 'setError'
_setErrorShowingLogFolder.__qualname__ = 'ErrorNotice.setError'
_setErrorShowingLogFolder.__wrapped__ = _setErrorButtonAlwaysOn
ErrorNotice.setError = _setErrorShowingLogFolder


# --- RG-95: the notice stays in front of the main window -----------------------------------
class _ReleaseOnClose(QObject):
    """The main window owns the notice only while it is open: a window that closes
    must not take the notice with it."""

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.Close and _notice is not None and _notice.windowHandle() is not None:
            _notice.windowHandle().setTransientParent(None)
        return False


_release = None


def _stayInFront(notice) -> None:
    global _release
    from foamflow.app import app
    window = getattr(app, 'window', None)
    handle = getattr(window, 'windowHandle', lambda: None)()
    if handle is None or notice.windowHandle() is None:
        return
    if notice.windowHandle().transientParent() is not handle:
        notice.windowHandle().setTransientParent(handle)
        if _release is None:
            _release = _ReleaseOnClose()
        window.installEventFilter(_release)
