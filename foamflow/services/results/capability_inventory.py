#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Machine-readable V1 Results capability contract.

This is deliberately independent of widgets.  Migration and audit tests use it
to detect an accidentally dropped command, object family, or export format.
"""
from __future__ import annotations

RESULTS_CATEGORIES = (
    'surfaces', 'graphics', 'scenes', 'images', 'reports', 'plots',
    'display_states', 'view_settings', 'animations',
)

SURFACE_TYPES = (
    'boundary', 'disk', 'isoSurface', 'line', 'rake', 'parallelogram',
    'plane', 'sphere', 'point', 'isoClip',
)

GRAPHIC_TYPES = (
    'mesh', 'contour', 'vectors', 'pathlines', 'particleTracks', 'custom',
)

REPORT_TYPES = (
    'force', 'point', 'surface', 'volume', 'flux', 'collateral',
    'functionObject', 'dpm',
)

PLOT_TYPES = ('xy', 'history', 'histogram', 'fft')

VIEW_SETTINGS = ('views', 'background', 'lights', 'annotations', 'colormap')
ANIMATION_TYPES = ('time', 'orbit', 'camera')
IMAGE_EXPORT_FORMATS = ('png', 'jpeg', 'tiff')
VIDEO_EXPORT_FORMATS = ('mp4', 'gif', 'png-sequence')


def snapshot() -> dict[str, tuple[str, ...]]:
    return {
        'categories': RESULTS_CATEGORIES,
        'surfaces': SURFACE_TYPES,
        'graphics': GRAPHIC_TYPES,
        'reports': REPORT_TYPES,
        'plots': PLOT_TYPES,
        'viewSettings': VIEW_SETTINGS,
        'animations': ANIMATION_TYPES,
        'imageExports': IMAGE_EXPORT_FORMATS,
        'videoExports': VIDEO_EXPORT_FORMATS,
    }
