# -*- coding: utf-8 -*-
"""Visible entry of one field (planning/MCP_SHOW_STEPS_PLAN_2026-12-20.md section 3.2, step 3; WF3).

For a field a connected program sets, the window shows the change through the widget itself:

* reveal: scroll the widget into view, focus it when FoamFlow already has the keyboard (never taken from
  another program), and draw an outline around it (an overlay frame; the widget's own style is untouched);
* enter, with the widget's signals blocked, so no page handler runs and nothing is written:

  ===========================  ===================================================================
  line edit, spin box          the old text selected, the new text typed in (at most ``typing`` s)
  drop-down                    the list opens on the new choice, then closes on it (only while
                               FoamFlow is the active program; else the choice is just set)
  check box, radio button      it toggles
  vector, table                each cell in turn, as for a box
  ===========================  ===================================================================

The operation then writes the store as it does without the show. :func:`enter` answers a ``restore``
callable that puts the old values back (signals blocked), used when the operation refused the change.
No system key presses are made.
"""
from __future__ import annotations

import asyncio
import logging
import math
from typing import Callable, Optional

logger = logging.getLogger(__name__)

TYPING_SECONDS = 0.3
FLASH_NAME = 'showSteps.flash'
FLASH_STYLE = ('QFrame#showSteps\\.flash { border: 2px solid #f59e0b; border-radius: 3px; '
               'background: transparent; }')


# --------------------------------------------------------------------------- helpers
def _alive(obj) -> bool:
    if obj is None:
        return False
    try:
        import shiboken6
        return shiboken6.isValid(obj)
    except Exception:                       # noqa: BLE001
        return True


class _Blocked:
    """Block the signals of every object given for the ``with`` block (restored as they were)."""

    def __init__(self, *objects):
        self._objects = [o for o in objects if o is not None]
        self._was = []

    def __enter__(self):
        self._was = [o.blockSignals(True) for o in self._objects]
        return self

    def __exit__(self, *exc):
        for o, was in zip(self._objects, self._was):
            if _alive(o):
                o.blockSignals(was)
        return False


def text_of(value) -> str:
    if isinstance(value, bool):
        return 'true' if value else 'false'
    if value is None:
        return ''
    return str(value)


def _sleep_default(seconds):
    return asyncio.sleep(max(0.0, float(seconds)))


def window_has_keyboard(widget) -> bool:
    """FoamFlow's window of ``widget`` is the active window: focusing in it takes nothing from another
    program."""
    from PySide6.QtWidgets import QApplication
    try:
        active = QApplication.activeWindow()
        return active is not None and widget is not None and active is widget.window()
    except Exception:                       # noqa: BLE001
        return False


# --------------------------------------------------------------------------- reveal
def reveal(widget) -> None:
    """Scroll every scroll area around ``widget`` to it; focus it if FoamFlow has the keyboard."""
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QScrollArea
    parent = widget.parentWidget()
    while parent is not None:
        if isinstance(parent, QScrollArea):
            try:
                parent.ensureWidgetVisible(widget, 24, 24)
            except Exception:               # noqa: BLE001
                pass
        parent = parent.parentWidget()
    if window_has_keyboard(widget) and widget.focusPolicy() != Qt.FocusPolicy.NoFocus:
        widget.setFocus(Qt.FocusReason.OtherFocusReason)


def openOptionsGroup(widget) -> None:
    """An option of a graphic sits in a group of the options bar (R11.26): open the group it is in first."""
    parent = widget
    while parent is not None:
        bar = getattr(parent, 'optionsBar', None)
        if bar is not None:
            bar.reveal(widget)
            return
        parent = parent.parentWidget()


def flash(widget):
    """An outline drawn over ``widget`` (a transparent frame on its window, mouse clicks pass through).
    Answers the frame; :func:`unflash` removes it."""
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtWidgets import QFrame
    top = widget.window()
    if top is None or top is widget:
        return None
    frame = QFrame(top)
    frame.setObjectName(FLASH_NAME)
    frame.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
    frame.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    frame.setStyleSheet(FLASH_STYLE)
    origin = widget.mapTo(top, QPoint(0, 0))
    frame.setGeometry(origin.x() - 3, origin.y() - 3, widget.width() + 6, widget.height() + 6)
    frame.show()
    frame.raise_()
    _follow(frame, widget, top)
    return frame


FOLLOW_MS = 40


def _follow(frame, widget, top) -> None:
    """Keep ``frame`` on ``widget`` while it lives. Live check 2026-12-20: on a page the show had just opened,
    the outline was placed before the page's layout settled and stayed ~570 px below the Change Type button.
    A timer owned by the frame re-reads the widget's place (dies with the frame); it writes nothing."""
    from PySide6.QtCore import QPoint, QTimer

    def sync():
        if not _alive(frame):
            return
        if not _alive(widget) or not widget.isVisibleTo(top):
            frame.hide()
            return
        origin = widget.mapTo(top, QPoint(0, 0))
        geometry = (origin.x() - 3, origin.y() - 3, widget.width() + 6, widget.height() + 6)
        if frame.geometry().getRect() != geometry:
            frame.setGeometry(*geometry)
        if not frame.isVisible():
            frame.show()
        frame.raise_()

    timer = QTimer(frame)
    timer.setInterval(FOLLOW_MS)
    timer.timeout.connect(sync)
    frame._showStepsFollow = timer
    timer.start()


def unflash(frame) -> None:
    if _alive(frame):
        timer = getattr(frame, '_showStepsFollow', None)
        if _alive(timer):
            timer.stop()                    # no re-sync of a frame on its way out (and the closure is released)
            try:
                timer.timeout.disconnect()
            except (RuntimeError, TypeError):
                pass
        frame._showStepsFollow = None
        frame.hide()
        frame.deleteLater()


# --------------------------------------------------------------------------- typing
async def _type(line_edit, new_text: str, typing: float, sleep) -> None:
    """Old text selected, then the new text typed in, in at most ``typing`` seconds (signals blocked)."""
    with _Blocked(line_edit):
        if typing <= 0:
            line_edit.setText(new_text)
            return
        line_edit.selectAll()
    if typing > 0:
        await sleep(typing * 0.25)
    if not _alive(line_edit):
        return
    steps = max(1, min(len(new_text), 6))
    for k in range(1, steps + 1):
        part = new_text[:math.ceil(len(new_text) * k / steps)]
        with _Blocked(line_edit):
            line_edit.setText(part)
        if k < steps:
            await sleep(typing * 0.75 / steps)
        if not _alive(line_edit):
            return


# --------------------------------------------------------------------------- per widget kind
async def _enter_line(widget, value, typing, sleep) -> Callable[[], None]:
    old = widget.text()
    await _type(widget, text_of(value), typing, sleep)

    def restore():
        if _alive(widget):
            with _Blocked(widget):
                widget.setText(old)
    return restore


async def _enter_spin(widget, value, typing, sleep) -> Callable[[], None]:
    from PySide6.QtWidgets import QSpinBox
    old = widget.value() if hasattr(widget, 'value') else None
    line = widget.lineEdit()
    try:
        number = int(value) if isinstance(widget, QSpinBox) else float(value)
    except (TypeError, ValueError):
        number = None
    if line is not None:
        await _type(line, text_of(number if number is not None else value), typing, sleep)
    if number is not None and _alive(widget) and hasattr(widget, 'setValue'):
        with _Blocked(widget, line):
            widget.setValue(number)

    def restore():
        if old is not None and _alive(widget):
            with _Blocked(widget, widget.lineEdit()):
                widget.setValue(old)
    return restore


def combo_index(combo, value) -> int:
    i = combo.findData(value)
    if i >= 0:
        return i
    text = text_of(value)
    i = combo.findText(text)
    if i >= 0:
        return i
    wanted = text.strip().lower()
    for i in range(combo.count()):
        if str(combo.itemData(i)).strip().lower() == wanted or combo.itemText(i).strip().lower() == wanted:
            return i
    return -1


async def _enter_combo(widget, value, typing, sleep) -> Callable[[], None]:
    old = widget.currentIndex()
    index = combo_index(widget, value)
    if index < 0:
        logger.info('show steps: %r is not a choice of %s', value, widget.objectName())
        return lambda: None
    if typing > 0 and window_has_keyboard(widget):
        try:
            widget.showPopup()
            view = widget.view()
            view.setCurrentIndex(widget.model().index(index, widget.modelColumn()))
            await sleep(typing)
        finally:
            if _alive(widget):
                widget.hidePopup()
    if _alive(widget):
        with _Blocked(widget):
            widget.setCurrentIndex(index)

    def restore():
        if _alive(widget):
            with _Blocked(widget):
                widget.setCurrentIndex(old)
    return restore


def _group_of(button) -> list:
    """The buttons a toggle of ``button`` may switch too (its button group, its auto-exclusive siblings)."""
    from PySide6.QtWidgets import QAbstractButton
    out = [button]
    group = getattr(button, 'group', lambda: None)()
    if group is not None:
        out += [b for b in group.buttons() if b is not button]
    elif button.autoExclusive() and button.parentWidget() is not None:
        out += [b for b in button.parentWidget().findChildren(QAbstractButton)
                if b is not button and b.autoExclusive() and b.parentWidget() is button.parentWidget()]
    return out


async def _enter_check(widget, value, typing, sleep) -> Callable[[], None]:
    from PySide6.QtWidgets import QRadioButton
    buttons = _group_of(widget)
    old = [(b, b.isChecked()) for b in buttons]
    checked = True if isinstance(widget, QRadioButton) and value is not False else bool(value)
    with _Blocked(*buttons, getattr(widget, 'group', lambda: None)()):
        widget.setChecked(checked)

    def restore():
        live = [b for b, _was in old if _alive(b)]
        with _Blocked(*live):
            for b, was in old:
                if _alive(b) and was:
                    b.setChecked(True)
            for b, was in old:
                if _alive(b) and not was:
                    b.setChecked(False)
    return restore


def _rows(value) -> list:
    if isinstance(value, dict):
        return [value]
    if isinstance(value, (list, tuple)):
        return list(value)
    return [value]


async def _enter_table(widget, value, typing, sleep) -> Callable[[], None]:
    from PySide6.QtWidgets import QLineEdit
    rows = _rows(value)
    cells = []
    headers = [widget.horizontalHeaderItem(c).text() if widget.horizontalHeaderItem(c) is not None else ''
               for c in range(widget.columnCount())]
    for r, row in enumerate(rows[:widget.rowCount()]):
        if isinstance(row, dict):
            for key, v in row.items():
                if key in headers:
                    cells.append((r, headers.index(key), v))
        elif isinstance(row, (list, tuple)):
            cells += [(r, c, v) for c, v in enumerate(row[:widget.columnCount()])]
        else:
            cells.append((r, 0, row))
    each = typing / max(1, len(cells)) if typing > 0 else 0.0
    restores = []
    model = widget.model()
    for r, c, v in cells:
        cell = widget.cellWidget(r, c)
        if isinstance(cell, QLineEdit):
            restores.append(await _enter_line(cell, v, each, sleep))
            continue
        item = widget.item(r, c)
        if item is None:
            continue
        old = item.text()
        with _Blocked(widget, model):
            item.setText(text_of(v))
        widget.viewport().update()
        restores.append(_item_restore(widget, item, old))
        if each > 0:
            await sleep(each)
        if not _alive(widget):
            break

    def restore():
        for fn in reversed(restores):
            fn()
    return restore


def _item_restore(table, item, old):
    def restore():
        if _alive(table):
            with _Blocked(table, table.model()):
                item.setText(old)
            table.viewport().update()
    return restore


async def _enter_vector(widget, value, typing, sleep) -> Callable[[], None]:
    from PySide6.QtWidgets import QLineEdit
    boxes = [b for b in widget.findChildren(QLineEdit) if b.isVisibleTo(widget)]
    boxes.sort(key=lambda b: (b.mapTo(widget, b.rect().topLeft()).y(), b.mapTo(widget, b.rect().topLeft()).x()))
    from foamflow.view.widgets.xyz_boxes import splitVector
    values = list(value) if isinstance(value, (list, tuple)) else splitVector(value) if hasattr(widget, 'carrier') else [value]
    each = typing / max(1, min(len(boxes), len(values))) if typing > 0 else 0.0
    restores = [await _enter_line(b, v, each, sleep) for b, v in zip(boxes, values)]

    def restore():
        for fn in reversed(restores):
            fn()
    return restore


async def _enter_plain(widget, value, typing, sleep) -> Callable[[], None]:
    old = widget.toPlainText()
    new = text_of(value)
    steps = max(1, min(len(new), 6)) if typing > 0 else 1
    for k in range(1, steps + 1):
        with _Blocked(widget, widget.document()):
            widget.setPlainText(new[:math.ceil(len(new) * k / steps)])
        if k < steps:
            await sleep(typing / steps)
        if not _alive(widget):
            break

    def restore():
        if _alive(widget):
            with _Blocked(widget, widget.document()):
                widget.setPlainText(old)
    return restore


async def _enter_list(widget, value, typing, sleep) -> Callable[[], None]:
    from PySide6.QtCore import Qt
    old = widget.currentRow()
    wanted = [text_of(v) for v in value] if isinstance(value, (list, tuple)) else [text_of(value)]
    found = [i for t in wanted for i in widget.findItems(t, Qt.MatchFlag.MatchExactly)]
    if found:
        with _Blocked(widget, widget.selectionModel()):
            widget.setCurrentItem(found[0])
        widget.scrollToItem(found[0])
        widget.viewport().update()

    def restore():
        if _alive(widget):
            with _Blocked(widget, widget.selectionModel()):
                widget.setCurrentRow(old)
    return restore


async def _enter_slider(widget, value, typing, sleep) -> Callable[[], None]:
    old = widget.value()
    try:
        number = int(round(float(value)))
    except (TypeError, ValueError):
        return lambda: None
    with _Blocked(widget):
        widget.setValue(number)

    def restore():
        if _alive(widget):
            with _Blocked(widget):
                widget.setValue(old)
    return restore


async def _enter_group(widget, value, typing, sleep) -> Callable[[], None]:
    old = widget.isChecked()
    with _Blocked(widget):
        widget.setChecked(bool(value))

    def restore():
        if _alive(widget):
            with _Blocked(widget):
                widget.setChecked(old)
    return restore


def kind_of_widget(widget, value=None) -> str:
    """The entry kind of ``widget``; '' (reveal, outline and hold only) for one the show cannot enter into,
    such as a colour button."""
    from PySide6.QtWidgets import (QAbstractButton, QAbstractSlider, QAbstractSpinBox, QComboBox, QGroupBox,
                                   QLineEdit, QListWidget, QPlainTextEdit, QTableWidget)
    if isinstance(widget, QPlainTextEdit):
        return 'plain'
    if isinstance(widget, QListWidget):
        return 'list'
    if isinstance(widget, QAbstractSlider):
        return 'slider'
    if isinstance(widget, QGroupBox):
        return 'group' if widget.isCheckable() else ''
    if isinstance(widget, QComboBox):
        return 'combo'
    if isinstance(widget, QAbstractSpinBox):
        return 'spin'
    if isinstance(widget, QLineEdit):
        return 'line'
    if isinstance(widget, QAbstractButton) and widget.isCheckable():
        return 'check'
    if isinstance(widget, QTableWidget):
        return 'table'
    if isinstance(value, (list, tuple)) and widget.findChildren(QLineEdit) or hasattr(widget, 'carrier'):
        return 'vector'
    return ''


_ENTER = {'line': _enter_line, 'spin': _enter_spin, 'combo': _enter_combo, 'check': _enter_check,
          'table': _enter_table, 'vector': _enter_vector, 'plain': _enter_plain, 'list': _enter_list,
          'slider': _enter_slider, 'group': _enter_group}


async def enter(widget, value, *, typing: float = TYPING_SECONDS, sleep=None) -> Optional[Callable[[], None]]:
    """Show ``value`` entered into ``widget`` (signals blocked). Answers a ``restore`` callable, or None when
    the widget is of no kind the show can enter into (it is then only revealed and outlined)."""
    sleep = sleep or _sleep_default
    kind = kind_of_widget(widget, value)
    fn = _ENTER.get(kind)
    if fn is None:
        return None
    return await fn(widget, value, typing, sleep)
