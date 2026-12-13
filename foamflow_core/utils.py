#!/usr/bin/env python
# -*- coding: utf-8 -*-

import asyncio
import os
import platform
import shutil
import sys
import uuid
from pathlib import Path

from PySide6.QtCore import QRect

_backgroundTasks = set()


def rmtree(path, ignore_errors=False, onerror=None):
    """Delete file tree immediately and safely in the background

    This function renames the path into temporary one and delete the path in the background

    Args:
        path:
        ignore_errors:
        onerror:

    Returns:

    """
    p = Path(path)
    if not p.exists():
        return

    target = p.parent / ('delete_me_' + str(uuid.uuid4()))
    try:
        p.rename(target)
    except OSError:
        # FF-0914: a locked file (Windows) can refuse the rename; ignore_errors / onerror cover it too,
        # and the tree is then deleted in place as far as it can be.
        if ignore_errors:
            shutil.rmtree(p, ignore_errors=True)
        elif onerror is not None:
            onerror(os.rename, str(p), sys.exc_info())
        else:
            raise
        return

    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:  # This function might be called in a thread
        loop = None

    if loop is not None:
        coro = asyncio.to_thread(shutil.rmtree, target, ignore_errors, onerror)
        task = asyncio.create_task(coro)

        _backgroundTasks.add(task)

        task.add_done_callback(_backgroundTasks.discard)
    else:  # loop is None
        shutil.rmtree(target, ignore_errors, onerror)


def getFit(window: QRect, display: QRect, frameTop: int = 31, frameSide: int = 8) -> QRect:
    """Fit a window's client rect inside `display` and keep the whole frame on-screen.

    `display` MUST be the availableGeometry of the screen the window will actually
    appear on (pick it with ``QGuiApplication.screenAt(window.center())``), NOT
    ``availableVirtualGeometry()``. Clamping against the multi-monitor *union* lets a
    window sized/placed for one monitor hang off the bottom or side of a shorter or
    horizontally-offset monitor — that was the off-screen-growth bug.

    Room is reserved for the window frame — the title bar above the client area and
    thin borders around it — so the title bar is never pushed above the top of the
    screen and the bottom border never lands under the taskbar.
    """
    x, y, width, height = window.getRect()

    # Largest client rect whose surrounding frame still fits the available area.
    width = max(1, min(width, display.width() - 2 * frameSide))
    height = max(1, min(height, display.height() - frameTop - frameSide))

    # Position so the entire frame stays on-screen: reserve frameTop for the title
    # bar and frameSide for the borders on every edge.
    minX = display.left() + frameSide
    minY = display.top() + frameTop
    maxX = display.right() - frameSide - width + 1
    maxY = display.bottom() - frameSide - height + 1
    x = min(max(x, minX), maxX)
    y = min(max(y, minY), maxY)

    return QRect(x, y, width, height)


def copyOrLink(source: Path, target: Path):
    if platform.system() == 'Windows':
        shutil.copy(source, target)
    else:
        target.symlink_to(os.path.relpath(source, target.parent))  # "walk_up" option for pathlib.Path.relative_to() is not available in python 3.9
