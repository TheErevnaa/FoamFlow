"""Read a Qt layout's items without wrapping them.

``QLayout.itemAt(i)`` (and ``QGridLayout.itemAtPosition``) hands back a
Python wrapper of the C++ ``QLayoutItem`` and PySide keeps that wrapper
registered for as long as the layout's own wrapper lives.  A ``QLayoutItem``
is not a QObject, so when Qt later deletes the item (its widget is deleted,
re-housed in another layout, or ``removeWidget`` is called) nothing tells
PySide: the registered wrapper now points at freed memory.  PySide 6.11 hands
such a stale wrapper back for a new object built at the recycled address and
crashes (dep-segv, 2026-11-06).

The helpers below find a layout's widgets and sub-layouts through objects Qt
does track: a layout's widgets are children of its parent widget and its
sub-layouts are QObject children of the layout, and ``QLayout.indexOf`` gives
the position of each without creating an item wrapper.  An index that holds
neither (a spacer, or a bare custom item) reads as ``(None, None)``.

``QFormLayout.itemAt(row, role)`` does not register its wrapper and
``takeAt`` hands ownership to Python, so neither needs these helpers.

PySide's ``addLayout``/``insertLayout`` glue also registers a wrapper for
every item already in the layout being added.  Where a widget of that row is
later deleted or re-housed on its own, add the layout while it is still empty
and fill it after (graphic_dialog.py), or see ``releaseItemWrappers``.
"""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QLayout, QWidget

_DIRECT = Qt.FindChildOption.FindDirectChildrenOnly


def layoutEntries(layout: QLayout) -> list:
    """``[(widget | None, subLayout | None)]`` for every index of ``layout``,
    in index order, found without wrapping a QLayoutItem."""
    count = layout.count()
    entries = [(None, None)] * count
    if not count:
        return entries
    host = layout.parentWidget()
    if host is not None:
        widgets = host.findChildren(QWidget, options=_DIRECT)
    else:   # a layout not installed yet: its widgets keep their own parents
        widgets = QApplication.allWidgets()
    for widget in widgets:
        i = layout.indexOf(widget)
        if 0 <= i < count:
            entries[i] = (widget, None)
    for sub in layout.findChildren(QLayout, options=_DIRECT):
        i = layout.indexOf(sub)
        if 0 <= i < count:
            entries[i] = (None, sub)
    return entries


def layoutWidgets(layout: QLayout) -> list:
    """The widgets ``layout`` holds directly, in index order."""
    return [w for w, _sub in layoutEntries(layout) if w is not None]


def childLayouts(layout: QLayout) -> list:
    """The sub-layouts ``layout`` holds directly, in index order."""
    return [sub for _w, sub in layoutEntries(layout) if sub is not None]


def widgetAt(layout: QLayout, index: int):
    """``layout.itemAt(index).widget()`` without wrapping the item."""
    entries = layoutEntries(layout)
    return entries[index][0] if 0 <= index < len(entries) else None


def layoutAt(layout: QLayout, index: int):
    """``layout.itemAt(index).layout()`` without wrapping the item."""
    entries = layoutEntries(layout)
    return entries[index][1] if 0 <= index < len(entries) else None


def isEmptySlot(layout: QLayout, index: int) -> bool:
    """True when ``index`` holds neither a widget nor a layout (a spacer)."""
    entries = layoutEntries(layout)
    return 0 <= index < len(entries) and entries[index] == (None, None)


def detachLayout(layout: QLayout, sub: QLayout) -> QLayout:
    """Take the sub-layout ``sub`` out of ``layout`` so it can be added to another
    layout (GW.6, 2026-12-08).  ``removeItem`` leaves C++ ownership where it is and
    ``setParent(None)`` lets ``addLayout`` adopt it (Qt refuses a layout that still
    has a parent).  Not ``takeAt``: that hands the item to a Python wrapper of its
    own, and re-adding the layout then frees it twice (heap corruption 0xc0000374)."""
    layout.removeItem(sub)
    sub.setParent(None)
    return sub


def clearLayout(layout: QLayout) -> None:
    """Empty ``layout`` without wrapping a QLayoutItem: its widgets are removed
    (kept, still parented to the host), its sub-layouts detached (``detachLayout``)
    and anything else (a spacer) taken and dropped."""
    while layout.count():
        widget, sub = layoutEntries(layout)[0]
        if widget is not None:
            layout.removeWidget(widget)
        elif sub is not None:
            detachLayout(layout, sub)
        else:
            layout.takeAt(0)


def releaseItemWrappers(layout: QLayout) -> None:
    """Unregister the Python wrappers of ``layout``'s own items; the items and
    their widgets stay.  For a row a generated ``setupUi`` added already filled
    and whose widgets are re-housed later.  Call it while the items still live."""
    import shiboken6
    for i, (_widget, sub) in enumerate(layoutEntries(layout)):
        if sub is None:     # a sub-layout's wrapper is a QObject's: Qt reports its end
            shiboken6.invalidate(layout.itemAt(i))
