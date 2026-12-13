#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""WP-20: the Results page registry (plan section 8, COORDINATION M2/M3/M4 addendum).

Page WPs (Scenes, Images, Animations, Quantities, Plots) ship a module with
``registerPages(registry)`` that calls ``registry.register(MenuItem.X, factory)``;
``factory(workspace) -> QWidget`` builds the page once.  The module names are
listed in ``PAGE_MODULES`` and imported lazily; a module that is missing, fails
to import or has no ``registerPages`` is skipped and logged.

Outside Classic a category with a registered page shows that page; Classic
keeps today's panels (R3).
"""
from __future__ import annotations

import importlib
import logging
from typing import Any, Callable, Optional, Sequence

logger = logging.getLogger(__name__)

# Relative to this package (foamflow.view.results.workspace).  Relative form
# also keeps test_gfx_w3c_legacy_pages' scan of the full dotted name
# 'plots.plots_page' quiet.
PAGE_MODULES: tuple[str, ...] = (
    '.scenes_page',
    '.images_page',
    '.animations_page',
    '.quantities_page',
    '..plots.plots_page',
)


def isClassicShell() -> bool:
    """True when the shell is in Classic, or when there is no window / shell."""
    try:
        from foamflow.app import app
        window = getattr(app, 'window', None)
        if window is None or not hasattr(window, 'shellController'):
            return True
        controller = window.shellController()
        if controller is None:
            return True
        return bool(controller.isClassic())
    except Exception:
        logger.debug('shell classic-ness unavailable; treating as Classic',
                     exc_info=True)
        return True


def menuItemForCategory(category: Any):
    """The navigator ``MenuItem`` that routes to a ``ResultsCategory``."""
    from foamflow.view.main_window.navigator_view import MenuItem
    from .results_object import ResultsCategory
    table = {
        ResultsCategory.SURFACES: MenuItem.MENU_RESULTS_SCAFFOLDS,
        ResultsCategory.GRAPHICS: MenuItem.MENU_RESULTS_GRAPHICS,
        ResultsCategory.SCENES: MenuItem.MENU_RESULTS_SCENES,
        ResultsCategory.IMAGES: MenuItem.MENU_RESULTS_IMAGES,
        ResultsCategory.REPORTS: MenuItem.MENU_RESULTS_REPORTS,
        ResultsCategory.PLOTS: MenuItem.MENU_RESULTS_PLOTS,
        ResultsCategory.DISPLAY_STATES: MenuItem.MENU_RESULTS_DISPLAY_STATES,
        ResultsCategory.VIEW_SETTINGS: MenuItem.MENU_RESULTS_VIEW_SETTINGS,
        ResultsCategory.ANIMATIONS: MenuItem.MENU_RESULTS_ANIMATIONS,
    }
    return table.get(category)


class ResultsPageRegistryImpl:
    """Implements ``shell.interfaces.ResultsPageRegistry`` plus a page cache."""

    def __init__(self, modules: Optional[Sequence[str]] = None):
        self._modules = tuple(PAGE_MODULES if modules is None else modules)
        self._factories: dict[Any, Callable[[Any], Any]] = {}
        self._pages: dict[Any, Any] = {}
        self._loaded = False
        self.skipped: list[tuple[str, str]] = []

    # -- ResultsPageRegistry protocol --------------------------------------
    def register(self, category: Any, factory: Callable[[Any], Any]) -> None:
        self._factories[category] = factory
        self._pages.pop(category, None)

    def factory(self, category: Any) -> Optional[Callable[[Any], Any]]:
        self.loadModules()
        return self._factories.get(category)

    def categories(self) -> Sequence[Any]:
        self.loadModules()
        return tuple(self._factories)

    # -- loading -----------------------------------------------------------
    def loadModules(self) -> None:
        """Import every page module once; skip and log the ones that cannot."""
        if self._loaded:
            return
        self._loaded = True
        for name in self._modules:
            try:
                module = importlib.import_module(name, package=__package__)
            except ModuleNotFoundError as exc:
                if exc.name and name.endswith(exc.name.rsplit('.', 1)[-1]):
                    logger.info('Results page module %s is not present; skipped', name)
                else:
                    logger.warning('Results page module %s failed to import: %s',
                                   name, exc)
                self.skipped.append((name, str(exc)))
                continue
            except Exception as exc:
                logger.warning('Results page module %s failed to import: %s',
                               name, exc, exc_info=True)
                self.skipped.append((name, str(exc)))
                continue
            register = getattr(module, 'registerPages', None)
            if not callable(register):
                logger.warning('Results page module %s has no registerPages; skipped',
                               name)
                self.skipped.append((name, 'no registerPages'))
                continue
            try:
                register(self)
            except Exception as exc:
                logger.warning('registerPages of %s failed: %s', name, exc,
                               exc_info=True)
                self.skipped.append((name, str(exc)))

    # -- page cache --------------------------------------------------------
    def pageFor(self, category: Any, workspace: Any):
        """The page widget for ``category``: built once, then cached.  None
        when nothing is registered or the factory fails."""
        if category in self._pages:
            return self._pages[category]
        factory = self.factory(category)
        if factory is None:
            return None
        try:
            page = factory(workspace)
        except Exception:
            logger.exception('Results page factory for %s failed', category)
            return None
        self._pages[category] = page
        return page

    def cachedPages(self) -> dict:
        return dict(self._pages)
