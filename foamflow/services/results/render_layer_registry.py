#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Owner-keyed actor registry for the canonical Results renderer."""
from __future__ import annotations

from collections.abc import Iterable

from PySide6.QtCore import QCoreApplication, QThread


def assert_gui_thread() -> None:
    app = QCoreApplication.instance()
    if app is not None and QThread.currentThread() is not app.thread():
        raise RuntimeError('live VTK renderer mutation must run on the GUI thread')


class RenderLayerRegistry:
    def __init__(self, renderer=None, render_callback=None):
        self._renderer = renderer
        self._render_callback = render_callback
        self._layers: dict[str, list] = {}
        self.changed_callback = None      # called after an owner came or went

    def bind(self, renderer, render_callback=None) -> None:
        assert_gui_thread()
        self.clear(render=False)
        self._renderer = renderer
        self._render_callback = render_callback

    def unbind(self) -> None:
        assert_gui_thread()
        self.clear(render=False)
        self._renderer = None
        self._render_callback = None

    def keys(self) -> tuple[str, ...]:
        return tuple(self._layers)

    def actors(self, owner: str) -> tuple:
        return tuple(self._layers.get(owner, ()))

    def replace(self, owner: str, actors: Iterable, *, render=True) -> None:
        assert_gui_thread()
        self.remove(owner, render=False)
        values = [actor for actor in actors if actor is not None]
        self._layers[str(owner)] = values
        if self._renderer is not None:
            for actor in values:
                self._renderer.AddViewProp(actor)
        self._changed()
        if render:
            self._render()

    def add_actor(self, owner: str, actor, *, render=True) -> None:
        """Attach one live prop to an owner without replacing sibling props."""
        assert_gui_thread()
        if actor is None:
            return
        key = str(owner)
        values = self._layers.setdefault(key, [])
        if actor in values:
            return
        values.append(actor)
        if self._renderer is not None:
            self._renderer.AddViewProp(actor)
        if render:
            self._render()

    def remove_actor(self, owner: str, actor, *, render=True) -> bool:
        """Detach one prop while preserving the owner's remaining facets."""
        assert_gui_thread()
        key = str(owner)
        values = self._layers.get(key)
        if values is None or actor not in values:
            return False
        values.remove(actor)
        if self._renderer is not None:
            self._renderer.RemoveViewProp(actor)
        if not values:
            self._layers.pop(key, None)
        if render:
            self._render()
        return True

    def remove(self, owner: str, *, render=True) -> None:
        assert_gui_thread()
        values = self._layers.pop(str(owner), [])
        if self._renderer is not None:
            for actor in values:
                self._renderer.RemoveViewProp(actor)
        self._changed()
        if render and values:
            self._render()

    def set_visible(self, owner: str, visible: bool, *, render=True) -> bool:
        assert_gui_thread()
        values = self._layers.get(str(owner))
        if values is None:
            return False
        for actor in values:
            actor.SetVisibility(bool(visible))
        if render:
            self._render()
        return True

    def clear(self, prefix: str | None = None, *, render=True) -> None:
        assert_gui_thread()
        keys = [key for key in self._layers
                if prefix is None or key.startswith(prefix)]
        for key in keys:
            self.remove(key, render=False)
        if render and keys:
            self._render()

    def _changed(self) -> None:
        if self.changed_callback is not None:
            self.changed_callback()

    def _render(self) -> None:
        if self._render_callback is not None:
            self._render_callback()
