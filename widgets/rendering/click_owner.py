#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""The tool of the 3D view that takes the next clicks (ruler, rotation centre).

The drag handles of a plane see a click before every other tool, and a click also selects the surface under it. While
a tool that needs clicks is on, both leave the click to it (RG-196)."""

import weakref

_owners = weakref.WeakSet()


def take(tool) -> None:
    _owners.add(tool)


def release(tool) -> None:
    _owners.discard(tool)


def taken() -> bool:
    return bool(len(_owners))
