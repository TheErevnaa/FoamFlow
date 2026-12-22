#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Model for objects shown in the Fluent-style Results object tree.

A :class:`ResultsObjectRef` is a lightweight, UI-facing handle that decouples
the tree from the concrete backing model (a Graphic display item, a saved
report, a plot definition, a scene/animation setting). The ``payload`` carries
the real object; ``category`` places it under a top-level tree node and
``kind`` distinguishes subtypes within a category for routing to the right
property panel (e.g. ``contour`` vs ``vectors`` under Graphics).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Optional
from uuid import UUID, uuid4


class ResultsCategory(Enum):
    SURFACES       = 'surfaces'        # noqa: E221  (scaffolds: planes, iso-surfaces, ...)
    GRAPHICS       = 'graphics'        # noqa: E221
    SCENES         = 'scenes'          # noqa: E221  (Fluent-style overlay compositors)
    IMAGES         = 'images'          # noqa: E221  (captured images and recordings)
    REPORTS        = 'reports'         # noqa: E221
    PLOTS          = 'plots'           # noqa: E221
    DISPLAY_STATES = 'display_states'  # noqa: E221
    VIEW_SETTINGS  = 'view_settings'   # noqa: E221
    ANIMATIONS     = 'animations'      # noqa: E221


# The Results pages, in the mockup's proposed tree order (RT_NEW).
RESULTS_PAGES: tuple[ResultsCategory, ...] = (
    ResultsCategory.SURFACES,
    ResultsCategory.GRAPHICS,
    ResultsCategory.PLOTS,
    ResultsCategory.REPORTS,
    ResultsCategory.SCENES,
    ResultsCategory.ANIMATIONS,
    ResultsCategory.IMAGES,
)

# Former pages kept as enum values (saved projects and old routes name them)
# -> the page they now live on. Display States are saved scenes; View
# Settings moved to the viewport View menu and fall back to Scenes.
FOLDED_CATEGORIES: dict[ResultsCategory, ResultsCategory] = {
    ResultsCategory.DISPLAY_STATES: ResultsCategory.SCENES,
    ResultsCategory.VIEW_SETTINGS:  ResultsCategory.SCENES,
}


def pageCategory(category: ResultsCategory) -> ResultsCategory:
    """The Results page a category is shown on (itself unless folded)."""
    return FOLDED_CATEGORIES.get(category, category)


# Every category node of the in-page object tree: the pages first, in RT_NEW
# order, then the folded ones (never selected by the navigator any more).
CATEGORY_ORDER: tuple[ResultsCategory, ...] = (
    *RESULTS_PAGES, *FOLDED_CATEGORIES)

# Untranslated fallbacks; the tree applies QObject.tr() at build time.
CATEGORY_TITLES: dict[ResultsCategory, str] = {
    ResultsCategory.SURFACES:       'Surfaces',
    ResultsCategory.GRAPHICS:       'Graphics',
    ResultsCategory.SCENES:         'Scenes',
    ResultsCategory.IMAGES:         'Images',
    ResultsCategory.PLOTS:          'Plots',
    ResultsCategory.REPORTS:        'Reports',
    ResultsCategory.DISPLAY_STATES: 'Display States',
    ResultsCategory.VIEW_SETTINGS:  'View Settings',
    ResultsCategory.ANIMATIONS:     'Animations',
}


@dataclass
class ResultsObjectRef:
    """One row in the Results object tree.

    Attributes
    ----------
    category   top-level group the row appears under.
    title      primary label (e.g. ``"Contour"``).
    kind       subtype within the category, used to route to a property panel
               (e.g. ``"contour"``, ``"vectors"``, ``"pathlines"``,
               ``"surface-report"``, ``"xy-plot"``). Free-form by design.
    subtitle   secondary label shown after the title (e.g. ``"p over plane-1"``).
    icon       optional resource/icon key the tree may render.
    visible    drives the per-row visibility checkbox (Graphics/Scene rows).
    checkable  whether the row shows a visibility checkbox at all (reports and
               plots are actions/definitions, not toggled scene objects).
    uid        stable identity for tree lookups; independent of the payload.
    payload    the backing model object (kept opaque here).
    """

    category: ResultsCategory
    title: str
    kind: str = ''
    subtitle: str = ''
    subcategory: str = ''
    icon: str = ''
    visible: bool = True
    checkable: bool = True
    uid: UUID = field(default_factory=uuid4)
    owner_uid: Optional[UUID] = None   # e.g. the Graphic that owns a display item
    payload: Optional[Any] = None

    def label(self) -> str:
        # RG-61: "pathlines-1: pathlines" says the same word twice
        said = self.subtitle and self.title.lower().replace(' ', '').startswith(
            self.subtitle.lower().replace(' ', '').rstrip('s'))
        return self.title if not self.subtitle or said else f'{self.title}: {self.subtitle}'
