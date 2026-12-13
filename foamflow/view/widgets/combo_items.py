"""Enable/disable combo-box entries without creating QStandardItem wrappers.

``combo.model().item(i)`` hands Python a PySide6 wrapper for the C++ item. When
the combo is later cleared, the C++ item is freed but the wrapper survives, and
Shiboken can hand that stale wrapper back for a new QEvent at the reused
address (native access violation in the next eventFilter). Going through the
model index never creates a wrapper.
"""
from PySide6.QtCore import Qt

_FLAGS_ROLE = Qt.ItemDataRole.UserRole - 1  # QStandardItemModel item-flags role


def setComboItemEnabled(combo, index, enabled, tooltip=None):
    model = combo.model()
    idx = model.index(index, 0)
    flags = model.flags(idx)
    flags = (flags | Qt.ItemFlag.ItemIsEnabled) if enabled \
        else (flags & ~Qt.ItemFlag.ItemIsEnabled)
    model.setData(idx, int(flags.value), _FLAGS_ROLE)
    if tooltip is not None:
        combo.setItemData(index, tooltip, Qt.ItemDataRole.ToolTipRole)


def disableComboItem(combo, index, tooltip=None):
    setComboItemEnabled(combo, index, False, tooltip)
