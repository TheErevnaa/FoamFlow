#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Cancellable create and edit of a Results graphic (GH R3T, T11).

Creating or editing a graphic reads the case at the graphic's time and cuts
its surfaces, which takes a minute on a 20 M cell mesh.  ``run`` does that
work as one job of the job system (``foamflow.core_utils.tasks``): the job is
held and cancelled with its owner, it counts as Results work (the busy
overlay over the viewport shows it, with its name and a Cancel link), and
``cancel`` stops it.

The callers split their work in two:

* the *build*: everything slow, with no change to the graphic, the scene or
  the project; it runs here and may be cancelled at any await;
* the *commit*: the changes, applied after the build returned, with no
  user-cancellable await in between.

Builds of different dialogs run side by side; the overlay names the newest
and its Cancel stops them all.

So a cancelled create leaves no half-made graphic anywhere, and a cancelled
edit leaves the graphic as it was.  A cancelled build raises
``GraphicBuildCancelled`` in the caller.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Awaitable, Callable, Optional

from foamflow.core_utils import tasks
from foamflow.view.results.graphics import offthread_jobs

logger = logging.getLogger(__name__)


class GraphicBuildCancelled(Exception):
    """The user cancelled the build of a graphic; nothing was changed."""


class _Build:
    def __init__(self, label: str, task: asyncio.Task, key):
        self.label = label
        self.task = task
        self.key = key


_builds: list = []          # running builds, oldest first
_listeners: list = []


def running() -> list:
    """The builds running now, oldest first."""
    return [b for b in _builds if not b.task.done()]


def current() -> Optional[_Build]:
    """The newest running build, or None."""
    builds = running()
    return builds[-1] if builds else None


def currentLabel() -> str:
    """The name the busy overlay shows: the newest build's label."""
    build = current()
    return build.label if build is not None else ''


def isRunning() -> bool:
    return current() is not None


def addListener(callback: Callable[[str], None]) -> None:
    """``callback(label)`` when the running builds change ('' when none runs)."""
    if callback not in _listeners:
        _listeners.append(callback)


def removeListener(callback) -> None:
    try:
        _listeners.remove(callback)
    except ValueError:
        pass


def _notify() -> None:
    label = currentLabel()
    for callback in list(_listeners):
        try:
            callback(label)
        except Exception:   # noqa: BLE001 - a listener never breaks a build
            logger.warning('graphic build listener failed', exc_info=True)


def cancel() -> bool:
    """Cancel every running build (the overlay's and the progress box's
    Cancel).  True if there was one to cancel."""
    builds = running()
    for build in builds:
        logger.info('graphic build cancelled by the user: %s', build.label)
        build.task.cancel()
    return bool(builds)


async def run(coro: Awaitable, *, label: str, owner: Any = None, key: Any = None):
    """Run ``coro`` (the build) as a cancellable job and return its result.

    ``owner``: the job system owner (its destruction cancels the build;
    default: the project).  ``key``: a build with the same key still running
    is replaced (the same dialog applied again: the newer request wins).

    Raises ``GraphicBuildCancelled`` when ``cancel`` stopped it or a newer
    build replaced it.  When the caller itself is cancelled (its dialog
    closed), the build is cancelled too and the caller's cancellation goes on."""
    if key is not None:
        for older in running():
            if older.key is key:
                older.task.cancel()
    task = tasks.spawn(coro, owner=owner if owner is not None else tasks.PROJECT,
                       name=label, report=False)
    build = _Build(label, task, key)
    _builds.append(build)
    offthread_jobs.track(task)
    _notify()
    try:
        await asyncio.wait({task})
    except asyncio.CancelledError:
        task.cancel()
        raise
    finally:
        if build in _builds:
            _builds.remove(build)
        _notify()
    if task.cancelled():
        raise GraphicBuildCancelled(label)
    return task.result()
