#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Machine-readable V1 Results capability contract.

This is deliberately independent of widgets.  Migration and audit tests use it
to detect an accidentally dropped command, object family, or export format.
"""
from __future__ import annotations

from dataclasses import dataclass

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


@dataclass(frozen=True)
class MediaFormat:
    """One export format: the single source the dialogs and writers read.

    ``suffix`` is what a new file gets; ``aliases`` are the other suffixes
    that name the same content (``.jpeg`` for JPEG).  ``maxFrames`` bounds a
    video recording so a forgotten recorder cannot fill the disk/memory.
    """
    id: str
    label: str
    suffix: str
    aliases: tuple[str, ...] = ()
    maxFrames: int = 0

    @property
    def suffixes(self) -> tuple[str, ...]:
        return (self.suffix,) + self.aliases

    @property
    def fileFilter(self) -> str:
        return f"{self.label} ({' '.join('*' + s for s in self.suffixes)})"


# GFX-E-10: the dialogs, file filters and exporters all derive from these.
MEDIA_FORMATS = {
    'png': MediaFormat('png', 'PNG', '.png'),
    'jpeg': MediaFormat('jpeg', 'JPEG', '.jpg', ('.jpeg',)),
    'tiff': MediaFormat('tiff', 'TIFF', '.tiff', ('.tif',)),
    'mp4': MediaFormat('mp4', 'MP4', '.mp4', maxFrames=36000),
    # GIF frames are staged on disk and all opened at finish: keep it small.
    'gif': MediaFormat('gif', 'GIF', '.gif', maxFrames=1500),
    'png-sequence': MediaFormat('png-sequence', 'PNG Sequence', '.png',
                                maxFrames=36000),
}


def imageExportFormats() -> tuple[MediaFormat, ...]:
    return tuple(MEDIA_FORMATS[key] for key in IMAGE_EXPORT_FORMATS)


def videoExportFormats() -> tuple[MediaFormat, ...]:
    return tuple(MEDIA_FORMATS[key] for key in VIDEO_EXPORT_FORMATS)


def imageFormatForSuffix(suffix: str) -> MediaFormat | None:
    suffix = (suffix or '').lower()
    return next((spec for spec in imageExportFormats()
                 if suffix in spec.suffixes), None)


def videoFormatForSuffix(suffix: str) -> MediaFormat | None:
    suffix = (suffix or '').lower()
    return next((spec for spec in videoExportFormats()
                 if suffix in spec.suffixes), None)


def sameMediaType(suffixA: str, suffixB: str) -> bool:
    """True when two suffixes name the same content type (.jpg == .JPEG)."""
    a, b = (suffixA or '').lower(), (suffixB or '').lower()
    if a == b:
        return True
    return any(a in spec.suffixes and b in spec.suffixes
               for spec in MEDIA_FORMATS.values())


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
