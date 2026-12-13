# -*- coding: utf-8 -*-
"""P3 G-18 / G-19: visible feedback on a numeric input.

A QLineEdit (or a spin box's line edit) with a validator drops a keystroke the
validator refuses without a word, and an entry that is not a usable number
stays in the box until a later Save refuses it (or the panel re-syncs, or the
spin box fixes it up, and the entry silently reverts).  ``installNumberCheck``
makes all of that visible:

* the box gets a red frame and the rule as its tooltip while its text is not
  a usable number (``invalid`` property True), and loses both once it is;
* a refused keystroke, or leaving the box while its text breaks the rule,
  pops the rule up as a tooltip at the box and records it as the
  ``rejectedMessage`` property.
"""
import math

from PySide6.QtCore import QEvent, QObject
from PySide6.QtWidgets import QAbstractSpinBox, QLineEdit, QToolTip

INVALID_STYLE = 'border: 2px solid #d32f2f;'


def parseFinite(text, conv=float):
    """``conv(text)`` when it is a finite number, else None."""
    try:
        value = conv(str(text).strip())
    except (TypeError, ValueError, OverflowError):
        return None
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


def numberProblem(text, conv=float, minimum=None, exclusive=True, maximum=None) -> bool:
    """True when ``text`` is not a finite ``conv`` number inside the bounds."""
    value = parseFinite(text, conv)
    if value is None:
        return True
    if minimum is not None and (value <= minimum if exclusive else value < minimum):
        return True
    if maximum is not None and value > maximum:
        return True
    return False


class _NumberCheck(QObject):
    def __init__(self, widget, message, rule):
        super().__init__(widget)
        self._widget = widget
        self._message = message
        self._rule = rule
        self._baseTip = widget.toolTip()
        self._refused = False
        self._edit = widget.findChild(QLineEdit) if isinstance(widget, QAbstractSpinBox) else widget
        # A spin box emits textChanged for a new value only (its line edit's
        # signals are blocked while it rewrites the text); its line edit
        # reports every typed edit (an emptied box too).  Listen to both.
        widget.textChanged.connect(self.check)
        if self._edit is not None and self._edit is not widget:
            self._edit.textChanged.connect(self.check)
        if self._edit is not None:
            self._edit.inputRejected.connect(self.announce)
        widget.installEventFilter(self)
        self.check()

    def text(self) -> str:
        w = self._widget
        return w.cleanText() if isinstance(w, QAbstractSpinBox) else w.text()

    def check(self, *_):
        bad = self._rule(self.text())
        if not bad and not self._refused:
            self._tellHost('clearInputMessage')
        if bad == bool(self._widget.property('invalid')):
            return
        self._widget.setProperty('invalid', bad)
        self._widget.setStyleSheet(INVALID_STYLE if bad else '')
        self._widget.setToolTip(self._message if bad else self._baseTip)

    def _tellHost(self, hook):
        """R6-GFX (G-18): a host panel that owns a message line (the graphic
        editor) shows the rule there too, where it stays until the entry is fixed."""
        parent = self._widget.parentWidget()
        while parent is not None:
            fn = getattr(parent, hook, None)
            if callable(fn):
                fn(self._message)
                return
            parent = parent.parentWidget()

    def announce(self):
        w = self._widget
        self._refused = True        # the message outlives the valid keys typed after the refused one
        w.setProperty('rejectedMessage', self._message)
        QToolTip.showText(w.mapToGlobal(w.rect().bottomLeft()), self._message, w)
        self._tellHost('showInputMessage')

    def eventFilter(self, obj, event):
        if obj is self._widget and event.type() == QEvent.Type.FocusOut:
            if self._rule(self.text()):
                self.announce()
            elif self._refused:
                self._refused = False
                self.check()
        return False


def installNumberCheck(widget, message: str, conv=float, minimum=None, exclusive=True,
                       maximum=None):
    """Red frame + tooltip ``message`` while ``widget``'s text breaks the rule;
    a refused keystroke, or leaving the box with a bad entry, shows ``message``
    at once.  Returns the check object (parented to ``widget``)."""
    return _NumberCheck(widget, message,
                        lambda text: numberProblem(text, conv, minimum, exclusive, maximum))
