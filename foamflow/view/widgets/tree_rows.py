"""Expanding every row of a tree whose rows build themselves when shown.

``QTreeView.expandAll`` emits ``expanded`` from the middle of its own layout, once
per row that has children. A slot that asks the tree where a row is (``itemAt``,
``itemBelow``, ``visualItemRect``) or sets a row's widget makes Qt lay the tree out
again inside the first layout. The outer layout then counts the rows of the first
group twice and writes row records after the end of its list. With two regions the
boundary list wrote one such record into memory of another object; Qt's style-sheet
parser or a rich text label often owned it, so FoamFlow crashed later, on the
Initialization page or on exit (test_19_reverseBurner, 2026-12-11).
"""
from __future__ import annotations

from PySide6.QtCore import QSignalBlocker
from PySide6.QtWidgets import QTreeView


def expandAllRows(tree: QTreeView) -> None:
    """Expand every row without telling the tree's listeners while Qt lays it out.

    A page that builds its rows on ``itemExpanded`` builds them after this call.
    """
    blocker = QSignalBlocker(tree)
    try:
        tree.expandAll()
    finally:
        blocker.unblock()
