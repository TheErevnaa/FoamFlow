#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Results > Images page (WP-27a, N-29 / N-30).

One gallery of everything that can be saved as a picture (graphics, plots,
monitor charts, scenes, saved media files) with multi-selection and a full
export panel that builds an `ExportSpec` for the WP-27b backend.

Layout of this module
---------------------
* `ImageItem`, `SelectionModel`            pure selection logic (no widgets)
* `ExportSettings`, `buildSpec`, ...        the XSPEC form state and its mapping
                                            onto `ExportSpec` (no widgets)
* `GalleryView`                             painted gallery: click, Ctrl, Shift,
                                            rubber band, Ctrl+A, Esc, header boxes
* `ExportPreview`, `ExportForm`             preview with crop box and the form
* `WorkspaceImageProvider`                  items / sources from the Results
                                            workspace and `MediaService`
* `ImagesPage`, `registerPages`             the page and its registry entry

Thumbnails are generated small and kept in memory only (nothing is written).
"""
from __future__ import annotations

import dataclasses
import logging
import math
import os
import re
import shutil
import tempfile
from collections import OrderedDict; from foamflow.view.widgets.layout_items import widgetAt  # noqa: E702
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

from PySide6.QtCore import QObject, QPoint, QPointF, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (QBrush, QColor, QFont, QFontMetrics, QImage,
                           QImageReader, QKeyEvent, QKeySequence, QPainter, QPen)
from PySide6.QtWidgets import (QApplication, QButtonGroup, QCheckBox,
                               QComboBox, QDoubleSpinBox, QFileDialog, QFrame,
                               QGroupBox, QHBoxLayout, QLabel, QLineEdit, QMenu,
                               QPushButton, QScrollArea, QSizePolicy, QSlider,
                               QSpinBox, QToolButton, QVBoxLayout, QWidget)

from foamflow.view.theming.status_colors import token
from foamflow.view.results.workspace.path_field import ElidedPathEdit, pathBlock
from foamflow.view.results.workspace.themed_style import bindMuted, bindStyle

logger = logging.getLogger(__name__)


def _exportSpecClass():
    """`ExportSpec` from the frozen shell contract (resolved at call time: the facade guard
    forbids importing a non-results view package here)."""
    from foamflow.view.shell.interfaces import ExportSpec
    return ExportSpec


VIEW_SIZE = (1280, 720)               # the window the export is sized against
CONTENT_FRACTION = (.14, .12, .74, .88)   # model box inside the view (mockup XCM)
LEGEND_FRACTION = (.79, .20, .83, .80)    # legend box (mockup XLG)

KIND_GFX, KIND_CHART, KIND_SCENE, KIND_FILE = 'gfx', 'chart', 'scene', 'file'

GROUP_ORDER = ('Contours', 'Vectors', 'Pathlines', 'Mesh', 'Particle Tracks', 'Custom',
               'Plots', 'Monitors and residuals', 'Scenes', 'Saved files')
GROUP_SHORT = {'Monitors and residuals': 'Monitors'}


# ====================================================================== #
# Items and selection (no widgets)
# ====================================================================== #
@dataclass
class ImageItem:
    id: str
    name: str
    sub: str = ''
    grp: str = ''
    kind: str = KIND_GFX
    path: Optional[Path] = None      # saved media file
    field: str = ''                  # used by the {field} file-name token
    ref: Any = None                  # opaque backing object (tree ref, media entry)


def orderedByGroup(items):
    """Stable order with every group contiguous, groups by first appearance."""
    groups = OrderedDict()
    for item in items:
        groups.setdefault(item.grp, []).append(item)
    return [item for members in groups.values() for item in members]


class SelectionModel(QObject):
    """Selection over the shown items. Mirrors the mockup's xSelBy / click rules.

    `shown()` is what the filter lets through, in display order; Shift ranges,
    Ctrl+A, group boxes and Invert all act on that list only. Items selected
    under another filter stay selected and are reported by `hiddenCount()`.
    """

    changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._items: list[ImageItem] = []
        self._filter = 'all'
        self._sel: set[str] = set()
        self._anchor: Optional[str] = None

    # -- data ----------------------------------------------------------
    def setItems(self, items) -> None:
        self._items = list(items)
        known = {i.id for i in self._items}
        self._sel &= known
        if self._anchor not in known:
            self._anchor = None
        self.changed.emit()

    def items(self) -> list:
        return list(self._items)

    def item(self, itemId) -> Optional[ImageItem]:
        return next((i for i in self._items if i.id == itemId), None)

    def setFilter(self, key: str) -> None:
        self._filter = key or 'all'
        self.changed.emit()

    def filterKey(self) -> str:
        return self._filter

    def shown(self) -> list:
        key = self._filter
        return orderedByGroup([i for i in self._items if key == 'all' or i.grp == key])

    def groups(self) -> list:
        """Group names in preferred order, then any others by appearance."""
        present = []
        for item in self._items:
            if item.grp not in present:
                present.append(item.grp)
        known = [g for g in GROUP_ORDER if g in present]
        return known + [g for g in present if g not in known]

    # -- queries -------------------------------------------------------
    def isSelected(self, itemId) -> bool:
        return itemId in self._sel

    def selectedIds(self) -> list:
        return [i.id for i in self._items if i.id in self._sel]

    def selectedItems(self) -> list:
        return [i for i in self._items if i.id in self._sel]

    def count(self) -> int:
        return len(self._sel)

    def hiddenCount(self) -> int:
        shown = {i.id for i in self.shown()}
        return len([s for s in self._sel if s not in shown])

    def allShownSelected(self) -> bool:
        shown = self.shown()
        return bool(shown) and all(i.id in self._sel for i in shown)

    def anchor(self) -> Optional[str]:
        return self._anchor

    def groupState(self, grp: str) -> tuple:
        """(selected, total) among the shown items of one group."""
        members = [i for i in self.shown() if i.grp == grp]
        return len([i for i in members if i.id in self._sel]), len(members)

    def chipCounts(self) -> list:
        """[(key, label, selected, total)] for the filter chips."""
        chips = [('all', 'All', len(self._sel), len(self._items))]
        for grp in self.groups():
            members = [i for i in self._items if i.grp == grp]
            chips.append((grp, GROUP_SHORT.get(grp, grp),
                          len([i for i in members if i.id in self._sel]), len(members)))
        return chips

    # -- mutations -----------------------------------------------------
    def click(self, itemId, ctrl: bool = False, shift: bool = False) -> None:
        shown = [i.id for i in self.shown()]
        if shift and self._anchor in shown and itemId in shown:
            a, b = shown.index(self._anchor), shown.index(itemId)
            if not ctrl:
                self._sel = set()
            self._sel.update(shown[min(a, b):max(a, b) + 1])
        elif ctrl:
            self._sel ^= {itemId}
            self._anchor = itemId
        else:
            self._sel = {itemId}
            self._anchor = itemId
        self.changed.emit()

    def toggle(self, itemId) -> None:
        self.click(itemId, ctrl=True)

    def toggleGroup(self, grp: str) -> None:
        """Group header box: everything shown in the group, or none of it."""
        members = [i.id for i in self.shown() if i.grp == grp]
        if not members:
            return
        if all(m in self._sel for m in members):
            self._sel -= set(members)
        else:
            self._sel.update(members)
        self.changed.emit()

    def selectAll(self) -> None:
        """Ctrl+A: every SHOWN item (items hidden by the filter are untouched)."""
        self._sel.update(i.id for i in self.shown())
        self.changed.emit()

    def deselectShown(self) -> None:
        self._sel -= {i.id for i in self.shown()}
        self.changed.emit()

    def clear(self) -> None:
        """Esc / Clear: nothing selected, hidden items included."""
        if self._sel:
            self._sel = set()
            self.changed.emit()

    def selectBy(self, key: str) -> None:
        shown = self.shown()
        if key == 'none':
            self.clear()
            return
        if key == 'all':
            self.selectAll()
            return
        if key == 'inv':
            for item in shown:
                self._sel ^= {item.id}
            self.changed.emit()
            return
        anchor = self.item(self._anchor) if self._anchor else None
        kind = (anchor.kind if anchor else KIND_GFX) if key == 'same' else key
        for item in shown:
            hit = item.kind == kind and (key != 'same' or anchor is None
                                         or anchor.kind != KIND_GFX or item.grp == anchor.grp)
            (self._sel.add if hit else self._sel.discard)(item.id)
        self.changed.emit()

    def setBand(self, hitIds, base) -> None:
        """Rubber band: `base` (previous selection with Ctrl, else empty) + hits."""
        self._sel = set(base) | set(hitIds)
        self.changed.emit()

    def snapshot(self) -> set:
        return set(self._sel)


# ====================================================================== #
# Export settings -> ExportSpec (no widgets)
# ====================================================================== #
FORMATS = {'raster': (('png', 'PNG'), ('jpg', 'JPEG'), ('tiff', 'TIFF'), ('bmp', 'BMP')),
           'vector': (('pdf', 'PDF'), ('svg', 'SVG'), ('eps', 'EPS'), ('ps', 'PostScript'))}
ASPECTS = {'16:9': 16 / 9, '4:3': 4 / 3, '3:2': 1.5, '1:1': 1.0, 'A4': 1 / 1.414}
NO_ALPHA = ('jpg', 'bmp')
PAGE_FORMATS = ('pdf', 'eps', 'ps')          # the formats with a page orientation
DEFAULT_PATTERN = '{name}_{field}_t{time}'
MAX_NAME_STEM = 120                          # SCN-05: keeps folder + name under MAX_PATH


def patternStem(pattern) -> str:
    """The pattern without a trailing file extension."""
    return re.sub(r'\.[A-Za-z0-9]+$', '', str(pattern or ''))


def normalisedPattern(pattern, fmt: str) -> str:
    """The pattern with the format's extension; an empty / dots-and-spaces
    pattern falls back to the default (SCN-24)."""
    stem = patternStem(pattern)
    if not stem.strip(' .'):
        stem = DEFAULT_PATTERN
    return stem + '.' + fmt


def aspectRatio(s) -> float:
    """SCN-13: width / height of the fixed-aspect crop; for a page format the
    Orientation decides which way round the ratio is."""
    ratio = ASPECTS[s.aspect]
    if s.fmt in PAGE_FORMATS:
        ratio = max(ratio, 1 / ratio) if s.orient == 'landscape' else min(ratio, 1 / ratio)
    return ratio


#: the Afterwards actions the page performs (FA-RR2-8)
AFTER_ACTIONS = ('open', 'clip')


@dataclass
class ExportSettings:
    """The XSPEC form state (names follow the mockup's XEDEF)."""
    fmt: str = 'png'
    ftype: str = 'raster'
    colour: str = 'colour'
    orient: str = 'landscape'
    jq: int = 95
    pngc: int = 6
    tiffc: str = 'lzw'
    vec3d: str = 'raster'
    vecres: int = 300
    smode: str = 'window'
    mult: int = 1
    pw: int = 1920
    ph: int = 1080
    mmw: float = 85.0
    dpi: int = 300
    aa: int = 8
    crop: str = 'none'
    margin: int = 12
    aspect: str = '16:9'
    cx0: float = 10.0
    cy0: float = 8.0
    cx1: float = 90.0
    cy1: float = 92.0
    bg: str = 'screen'
    bgc: str = '#ffffff'
    paper: bool = False
    rmw: bool = False
    rmtol: int = 12
    rmsoft: bool = True
    rmkeep: bool = True
    legend: bool = True
    axes: bool = True
    stamp: bool = True
    ann: bool = True
    title: bool = False
    ttl: str = ''
    ruler: bool = False
    times: str = 'current'
    tFrom: float = 0.0
    tTo: float = 20.0
    tEvery: float = 1.0
    cam: str = 'own'
    folder: str = ''
    pattern: str = '{name}_{field}_t{time}.png'
    exists: str = 'number'
    pdf1: bool = False
    zip: bool = False
    after: list = field(default_factory=list)      # RG-121: no folder window opens by itself
    preset: str = 'custom'

    def fix(self, pattern: bool = True) -> None:
        """Keep fmt inside the chosen file type and (unless ``pattern`` is False:
        the user is typing it, SCN-01) the pattern's extension in step."""
        formats = [f for f, _ in FORMATS[self.ftype]]
        if self.fmt not in formats:
            self.fmt = formats[0]
        # FA-RR2-8: 'report' (Add to the case report) had no action; the case
        # report already takes the pictures ticked on this page
        self.after = [a for a in (self.after or []) if a in AFTER_ACTIONS]
        if pattern:
            self.pattern = normalisedPattern(self.pattern, self.fmt)

    def applyPreset(self, key: str) -> None:
        for name, value in _presetValues(key).items():
            setattr(self, name, value)
        self.preset = key
        self.fix()

    def noAlpha(self) -> bool:
        return self.fmt in NO_ALPHA

    def clearBackground(self) -> bool:
        """The picture will carry an alpha channel (drives the checkerboard)."""
        return (not self.noAlpha()
                and (self.bg == 'transparent' or (self.rmw and (self.bg == 'white' or self.paper))))

    def toDict(self) -> dict:
        return dataclasses.asdict(self)

    @classmethod
    def fromDict(cls, data) -> 'ExportSettings':
        known = {f.name for f in dataclasses.fields(cls)}
        out = cls(**{k: v for k, v in (data or {}).items() if k in known})
        out.fix()
        return out


PRESETS = {
    'report': {'n': 'Report',
               'd': 'Tight crop, white paper, 160 mm wide at 300 DPI, PNG',
               'v': dict(ftype='raster', fmt='png', smode='print', mmw=160, dpi=300, crop='tight',
                         margin=12, bg='white', paper=True, rmw=False, colour='colour', stamp=False)},
    'slide': {'n': 'Slide 16:9',
              'd': '1920 x 1080, cropped to 16:9 around the model, background as on screen',
              'v': dict(ftype='raster', fmt='png', smode='pixels', pw=1920, ph=1080, crop='aspect',
                        aspect='16:9', margin=24, bg='screen', paper=False, rmw=False)},
    'journal': {'n': 'Journal figure',
                'd': 'Single column 85 mm at 600 DPI, tight crop, transparent, LZW TIFF',
                'v': dict(ftype='raster', fmt='tiff', tiffc='lzw', smode='print', mmw=85, dpi=600,
                          crop='tight', margin=6, bg='transparent', paper=True, stamp=False,
                          axes=False)},
    'web': {'n': 'Web / email',
            'd': 'JPEG quality 85, 1280 wide, tight crop on white',
            'v': dict(ftype='raster', fmt='jpg', jq=85, smode='pixels', pw=1280, ph=720,
                      crop='tight', margin=16, bg='white', rmw=False)},
    'cutout': {'n': 'Cut-out',
               'd': 'Remove every white pixel connected to the border, tight crop, PNG with alpha',
               'v': dict(ftype='raster', fmt='png', smode='window', mult=2, crop='tight', margin=4,
                         bg='white', paper=True, rmw=True, rmtol=12, rmsoft=True, rmkeep=True)},
    'vector': {'n': 'Vector',
               'd': 'SVG, tight crop, transparent; the 3D model is embedded at 300 DPI',
               'v': dict(ftype='vector', fmt='svg', vec3d='raster', vecres=300, crop='tight',
                         margin=8, bg='transparent')},
}


def cropFraction(s: ExportSettings, view=VIEW_SIZE, content=CONTENT_FRACTION,
                 legend=LEGEND_FRACTION) -> list:
    """The part of the view that is written, as fractions [x0, y0, x1, y1]."""
    vw, vh = view
    if s.crop == 'custom':
        x0, x1 = sorted((s.cx0 / 100.0, s.cx1 / 100.0))
        y0, y1 = sorted((s.cy0 / 100.0, s.cy1 / 100.0))
        return [x0, y0, x1, y1]
    if s.crop == 'none':
        return [0.0, 0.0, 1.0, 1.0]
    x0, y0, x1, y1 = content
    # FA-RR2-5: a tight crop keeps every drawn pixel (crop_tight takes the
    # content box), so a shown legend, stamp or title is always inside
    if s.legend:
        x1 = max(x1, legend[2])
    if s.stamp or s.title:
        y0 = min(y0, .03)
        if s.stamp:
            x0 = min(x0, .02)
    m = s.margin / float(vw)
    x0, x1 = x0 - m, x1 + m
    y0, y1 = y0 - m * vw / vh, y1 + m * vw / vh
    if s.crop == 'aspect':
        ratio = aspectRatio(s)
        w, h = (x1 - x0) * vw, (y1 - y0) * vh
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        bw, bh = w, h
        if bw / bh < ratio:
            bw = bh * ratio
        else:
            bh = bw / ratio
        x0, x1 = cx - bw / (2 * vw), cx + bw / (2 * vw)
        y0, y1 = cy - bh / (2 * vh), cy + bh / (2 * vh)
        return [x0, y0, x1, y1]      # SCN-13: padded past the view, never clamped
    return [max(0.0, min(1.0, v)) for v in (x0, y0, x1, y1)]


def cropIsEmpty(s: ExportSettings, view=VIEW_SIZE) -> bool:
    """SCN-23: a Region crop narrower or lower than 2 px of the view."""
    if s.crop != 'custom':
        return False
    x0, y0, x1, y1 = cropFraction(s, view)
    return (x1 - x0) * view[0] < 2 or (y1 - y0) * view[1] < 2


def outputSize(s: ExportSettings, view=VIEW_SIZE, content=CONTENT_FRACTION) -> tuple:
    """Output (width, height) in pixels, as the mockup's xDims."""
    vw, vh = view
    r = cropFraction(s, view, content)
    fw, fh = max(1e-6, r[2] - r[0]), max(1e-6, r[3] - r[1])
    if s.smode == 'window':
        return max(1, round(vw * s.mult * fw)), max(1, round(vh * s.mult * fh))
    if s.smode == 'pixels' and s.crop == 'none':
        return int(s.pw), int(s.ph)
    width = round(s.mmw / 25.4 * s.dpi) if s.smode == 'print' else int(s.pw)
    ratio = (fw * vw) / (fh * vh)
    return max(1, int(width)), max(1, round(width / ratio))


def describeOutput(s: ExportSettings, view=VIEW_SIZE, content=CONTENT_FRACTION) -> str:
    w, h = outputSize(s, view, content)
    mm = lambda v: round(v / s.dpi * 25.4)           # noqa: E731
    alpha = (not s.noAlpha()) and (s.bg == 'transparent' or s.rmw)
    ch = ('1-bit' if s.colour == 'mono' else 'grayscale' if s.colour == 'gray'
          else 'RGBA' if alpha else 'RGB')
    tail = ' - the width is fixed, the height follows the crop' \
        if s.smode != 'window' and s.crop != 'none' else ''
    if cropIsEmpty(s, view):
        return 'The region is empty: give it a width and a height'
    # SCN-12: a tight crop is measured on the rendered pixels, so its size is an estimate
    about = 'about ' if s.crop == 'tight' or (s.crop == 'aspect' and s.smode == 'window') else ''
    return f'{about}{w} x {h} px - {mm(w)} x {mm(h)} mm at {s.dpi} DPI - {s.fmt.upper()} - {ch}{tail}'


def buildSpec(s: ExportSettings, path: str = '', view=VIEW_SIZE,
              content=CONTENT_FRACTION):
    """Map the form onto the WP-27b `ExportSpec` (fields that do not exist go to extra)."""
    w, h = outputSize(s, view, content)
    vector = s.ftype == 'vector'
    background, transparent = None, False
    if s.bg == 'white':
        background = '#ffffff'
    elif s.bg == 'colour':
        background = s.bgc
    elif s.bg == 'transparent':
        transparent = True
    region = None
    if s.crop == 'custom':
        x0, y0, x1, y1 = cropFraction(s, view, content)
        region = (round(x0 * view[0]), round(y0 * view[1]),
                  round(x1 * view[0]), round(y1 * view[1]))
    after = 'none'
    if 'open' in s.after:
        after = 'folder'
    elif 'clip' in s.after:
        after = 'copy'
    extra = {
        'cropMargin': int(s.margin),
        'rulerLengthPx': max(1, int(w * 0.2)),
        'rulerLabel': '',
        'whiteTol': int(s.rmtol),
        'whiteSoft': 16 if s.rmsoft else 0,
        'whiteBorderOnly': bool(s.rmkeep),
        'whitePaper': bool(s.paper),
        'axes': bool(s.axes),
        'stamp': bool(s.stamp),
        'times': s.times,
        'timeFrom': float(s.tFrom),
        'timeTo': float(s.tTo),
        'timeEvery': float(s.tEvery),
        'camera': s.cam,
        'antiAlias': int(s.aa),
        'pngCompression': int(s.pngc),
        'tiffCompression': s.tiffc,
        'orientation': s.orient,
        'existsPolicy': s.exists,
        'preset': s.preset,
        # SCN-12/13: how the writer reaches the size the form shows
        'sizeMode': s.smode,
        'mult': int(s.mult),
        'heightFollows': s.smode != 'window' and s.crop == 'tight',
    }
    if s.crop == 'aspect':
        extra['aspectRatio'] = aspectRatio(s)
    if vector:
        extra['gl2psRaster'] = s.vec3d == 'raster'
    return _exportSpecClass()(
        path=str(path), fmt=s.fmt, vector=vector, widthPx=w, heightPx=h,
        sizeByPrint=s.smode == 'print',
        printWidthMm=float(s.mmw) if s.smode == 'print' else 0.0,
        printHeightMm=round(h / max(1, s.dpi) * 25.4, 3) if s.smode == 'print' else 0.0,
        dpi=int(s.vecres if vector and s.vec3d == 'raster' else s.dpi),
        colouring={'colour': 'colour', 'gray': 'grayscale', 'mono': 'mono'}[s.colour],
        crop={'none': 'none', 'tight': 'tight', 'aspect': 'aspect', 'custom': 'region'}[s.crop],
        cropRegion=region, background=background, transparent=transparent,
        removeWhite=bool(s.rmw), title=((s.ttl or '{name}') if s.title else ''),
        ruler=bool(s.ruler), legend=bool(s.legend), annotations=bool(s.ann),
        asSeen=False, multiPagePdf=bool(s.pdf1 and s.fmt == 'pdf'), zip=bool(s.zip),
        afterExport=after, jpegQuality=int(s.jq), extra=extra)


def exportCounts(s: ExportSettings, items, timeCount: int = 1, times=None,
                 canStep: bool = True) -> dict:
    """Items and files the current selection will write (mockup expCount).
    ``times``: the written times the export will step through, when known;
    ``canStep`` False: the view cannot change time, so one file per item (SCN-02)."""
    live = len([i for i in items if i.kind not in (KIND_FILE, KIND_CHART)])
    other = len(items) - live
    if s.times == 'current' or not canStep:
        nt = 1
    elif times is not None:
        nt = max(1, len(times))
    elif s.times == 'all':
        nt = max(1, int(timeCount))
    else:
        nt = max(1, int((s.tTo - s.tFrom) / max(1e-9, s.tEvery) + 1e-9) + 1)
    files = live * nt + other
    if s.fmt == 'pdf' and s.pdf1 and files:
        files = 1
    return {'n': len(items), 'files': files, 'nt': nt}


_BAD_NAME = re.compile(r'[<>:"/\\|?*\x00-\x1f]+')


def fileNameFor(item: ImageItem, s: ExportSettings, index: int, timeText: str = '') -> str:
    """The file name: the pattern filled in, made safe, capped in length, with
    the format's extension (applied here, not while the pattern is typed)."""
    stem = Path(item.name).stem if item.kind == KIND_FILE else item.name
    fieldName = item.field or ('plot' if item.kind == KIND_CHART else 'view')

    def expand(pattern) -> str:
        text = (patternStem(pattern).replace('{name}', stem).replace('{field}', fieldName)
                .replace('{time}', timeText or 'now').replace('{n}', f'{index + 1:03d}'))
        return _BAD_NAME.sub('_', text).strip(' .')
    text = expand(s.pattern) or expand(DEFAULT_PATTERN)
    text = text[:MAX_NAME_STEM].rstrip(' .') or f'image_{index + 1:03d}'
    return f'{text}.{s.fmt}'


def _osErrorText(exc) -> str:
    """A readable reason instead of '[Errno 22] Invalid argument: <path>' (SCN-03/05)."""
    if isinstance(exc, OSError) and exc.strerror:
        name = Path(str(exc.filename)).name if exc.filename else ''
        reason = exc.strerror
        if isinstance(exc, FileNotFoundError) or getattr(exc, 'winerror', None) in (3, 21):
            reason = 'the drive or folder does not exist'
        elif getattr(exc, 'errno', None) == 22 or getattr(exc, 'winerror', None) == 123:
            reason = 'the name is not valid here (too long, or a character the system refuses)'
        return f'{reason} ({name})' if name else reason
    return str(exc)


def resolveCollision(path: Path, policy: str, ask: Optional[Callable] = None,
                     taken=()) -> Path:
    """Apply 'If the file exists': overwrite, add a number, or ask.  A name
    already written by this export (``taken``) is never overwritten: it gets
    a number whatever the policy (T3-32)."""
    taken = {os.path.normcase(str(t)) for t in taken}

    def free(p):
        return not p.exists() and os.path.normcase(str(p)) not in taken

    if free(path):
        return path
    if os.path.normcase(str(path)) not in taken and (
            policy == 'overwrite' or (policy == 'ask' and ask is not None and ask(path))):
        return path
    n = 2
    while True:
        cand = path.with_name(f'{path.stem}_{n}{path.suffix}')
        if free(cand):
            return cand
        n += 1


# ====================================================================== #
# Thumbnails (in memory only)
# ====================================================================== #
THUMB_W, THUMB_H = 168, 100
_THUMBS: 'OrderedDict[str, QImage]' = OrderedDict()
_THUMB_LIMIT = 400


def _placeholder(item: ImageItem) -> QImage:
    img = QImage(THUMB_W, THUMB_H, QImage.Format.Format_ARGB32_Premultiplied)
    p = QPainter(img)
    try:
        if item.kind == KIND_CHART:
            p.fillRect(img.rect(), QColor(token('chart.bg')))
            p.setPen(QPen(QColor(token('chart.grid')), 1))
            for y in range(20, THUMB_H, 20):
                p.drawLine(6, y, THUMB_W - 6, y)
            p.setPen(QPen(QColor(token('accent')), 2))
            pts = [QPoint(6 + i * 8, int(THUMB_H / 2 + 28 * math.sin(i / 2.2 + len(item.name))))
                   for i in range(21)]
            p.drawPolyline(pts)
        else:
            top, bottom = QColor(token('viewport.top')), QColor(token('viewport.bottom'))
            p.fillRect(img.rect(), top)
            from PySide6.QtGui import QLinearGradient
            grad = QLinearGradient(0, 0, 0, THUMB_H)
            grad.setColorAt(0, top)
            grad.setColorAt(1, bottom)
            p.fillRect(img.rect(), QBrush(grad))
            model = QRect(int(THUMB_W * .14), int(THUMB_H * .14), int(THUMB_W * .6), int(THUMB_H * .72))
            hue = (sum(map(ord, item.grp or item.kind)) * 37) % 360
            p.setBrush(QColor.fromHsv(hue, 150, 215, 200))
            p.setPen(Qt.PenStyle.NoPen)
            if item.kind != KIND_GFX:
                p.drawRoundedRect(model, 6, 6)
            else:
                p.setPen(QColor(token('text.secondary')))
                p.drawText(img.rect(), Qt.AlignmentFlag.AlignCenter, 'Not displayed yet')
            if item.kind == KIND_SCENE:
                p.setPen(QColor(token('text.primary')))
                p.drawText(img.rect(), Qt.AlignmentFlag.AlignCenter, 'scene')
    finally:
        p.end()
    return img


def thumbnailFor(item: ImageItem) -> QImage:
    """Small thumbnail, cached in memory. Saved files are decoded scaled."""
    cached = _THUMBS.get(item.id)
    if cached is not None:
        _THUMBS.move_to_end(item.id)
        return cached
    img = None
    from foamflow.view.results.workspace import saved_thumbs
    if item.kind == KIND_FILE and item.path is not None:
        img = saved_thumbs.decodeScaled(item.path)
    elif item.kind == KIND_SCENE and item.ref is not None:
        img = saved_thumbs.loadThumb(saved_thumbs.sceneKey(getattr(item.ref, 'uid', '')))
    elif item.kind == KIND_GFX:
        img = saved_thumbs.loadThumb(item.id)       # taken when it was last on screen
    if img is None:
        img = _placeholder(item)
    _THUMBS[item.id] = img
    while len(_THUMBS) > _THUMB_LIMIT:
        _THUMBS.popitem(last=False)
    return img


def dropThumbnails(itemId: Optional[str] = None) -> None:
    if itemId is None:
        _THUMBS.clear()
    else:
        _THUMBS.pop(itemId, None)


_CONTENT_CACHE: dict = {}


def contentFractionFor(item: Optional[ImageItem]) -> tuple:
    """Where the content sits in the picture, for the crop preview.

    Saved files are measured (tight bounding box of a small copy); everything
    else uses the mockup's model box."""
    if item is None or item.kind != KIND_FILE or item.path is None:
        return CONTENT_FRACTION
    if item.id in _CONTENT_CACHE:
        return _CONTENT_CACHE[item.id]
    value = CONTENT_FRACTION
    try:
        from PIL import Image
        from foamflow.base.render import image_post as ip
        with Image.open(item.path) as handle:
            handle.draft('RGB', (256, 256))
            small = handle.convert('RGBA')
            small.thumbnail((256, 256))
        box = ip.content_bbox(small, None, 8)
        if box is not None:
            value = (box[0] / small.width, box[1] / small.height,
                     box[2] / small.width, box[3] / small.height)
    except Exception:
        logger.debug('images: content box unavailable for %s', item.path, exc_info=True)
    _CONTENT_CACHE[item.id] = value
    return value


# ====================================================================== #
# Gallery
# ====================================================================== #
CARD_W, CARD_H, GAP, HEADER_H, PAD = 172, 150, 8, 26, 4
BOX = 15


def _ctrl(event) -> bool:
    mods = event.modifiers()
    return bool(mods & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.MetaModifier))


def _shift(event) -> bool:
    return bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)


class GalleryView(QWidget):
    """Painted gallery with group headers, thumbnail cards and rubber band."""

    editRequested = Signal(str)
    duplicateRequested = Signal(str)
    contextRequested = Signal(str, QPoint)

    def __init__(self, model: SelectionModel, parent=None):
        super().__init__(parent)
        self.setObjectName('results.images.gallery')
        self._model = model
        self._cards: list = []        # (id, QRect)
        self._headers: list = []      # (grp, QRect)
        self._hover: Optional[str] = None
        self._press: Optional[tuple] = None
        self._band: Optional[QRect] = None
        self._bandBase: set = set()
        self._bandMoved = False
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.MinimumExpanding)
        model.changed.connect(self._onModelChanged)
        self._relayout()

    # -- geometry ------------------------------------------------------
    def _relayout(self) -> None:
        width = max(CARD_W + 2 * PAD, self.width())
        perRow = max(1, (width - 2 * PAD + GAP) // (CARD_W + GAP))
        self._cards, self._headers = [], []
        y, last, col = PAD, None, 0
        for item in self._model.shown():
            if item.grp != last:
                if last is not None:
                    y += CARD_H + GAP if col else 0
                    y += 2
                self._headers.append((item.grp, QRect(PAD, y, width - 2 * PAD, HEADER_H)))
                y += HEADER_H + 4
                last, col = item.grp, 0
            if col >= perRow:
                col = 0
                y += CARD_H + GAP
            self._cards.append((item.id, QRect(PAD + col * (CARD_W + GAP), y, CARD_W, CARD_H)))
            col += 1
        total = y + (CARD_H + PAD if self._cards else PAD + 24)
        if self.minimumHeight() != total:
            self.setMinimumHeight(total)
        self.updateGeometry()

    def _onModelChanged(self) -> None:
        self._relayout()
        self.update()

    def resizeEvent(self, event):
        self._relayout()
        super().resizeEvent(event)

    def sizeHint(self):
        return QSize(CARD_W * 3 + 2 * GAP + 2 * PAD, max(120, self.minimumHeight()))

    def cardRect(self, itemId) -> QRect:
        return next((r for i, r in self._cards if i == itemId), QRect())

    def headerRect(self, grp) -> QRect:
        return next((r for g, r in self._headers if g == grp), QRect())

    def headerBoxRect(self, grp) -> QRect:
        r = self.headerRect(grp)
        return QRect(r.left() + 6, r.top() + (r.height() - BOX) // 2, BOX, BOX)

    def cardBoxRect(self, itemId) -> QRect:
        r = self.cardRect(itemId)
        return QRect(r.left() + 6, r.top() + 6, BOX, BOX)

    def _actionRects(self, item: ImageItem, card: QRect) -> list:
        names = ['dup', 'edit'] if item.kind == KIND_FILE else ['dup'] if item.kind == KIND_GFX else []
        out, x = [], card.right() - 6 - 20
        for name in reversed(names):
            out.append((name, QRect(x, card.top() + 5, 20, 20)))
            x -= 24
        return out

    def actionRect(self, itemId, name) -> QRect:
        item = self._model.item(itemId)
        if item is None:
            return QRect()
        return next((r for n, r in self._actionRects(item, self.cardRect(itemId)) if n == name), QRect())

    def _hit(self, pos: QPoint) -> tuple:
        for grp, r in self._headers:
            if self.headerBoxRect(grp).adjusted(-3, -3, 3, 3).contains(pos):
                return 'hbox', grp
            if r.contains(pos):
                return 'header', grp
        for itemId, r in self._cards:
            if not r.contains(pos):
                continue
            item = self._model.item(itemId)
            if self.cardBoxRect(itemId).adjusted(-2, -2, 2, 2).contains(pos):
                return 'box', itemId
            for name, ar in self._actionRects(item, r):
                if ar.contains(pos):
                    return 'act:' + name, itemId
            return 'card', itemId
        return 'none', None

    # -- painting ------------------------------------------------------
    def _drawBox(self, p: QPainter, rect: QRect, state: int) -> None:
        p.setPen(QPen(QColor(token('border.focus' if state else 'border')), 1))
        p.setBrush(QColor(token('accent' if state else 'bg.input')))
        p.drawRoundedRect(rect, 3, 3)
        if state:
            p.setPen(QPen(QColor(token('accent.text')), 2))
            if state == 1:
                p.drawLine(rect.left() + 3, rect.center().y(), rect.left() + 6, rect.bottom() - 4)
                p.drawLine(rect.left() + 6, rect.bottom() - 4, rect.right() - 3, rect.top() + 4)
            else:
                p.drawLine(rect.left() + 3, rect.center().y(), rect.right() - 3, rect.center().y())

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        base = QFont(self.font())
        small = QFont(base)
        small.setPointSizeF(max(7.0, base.pointSizeF() - 1))
        for grp, r in self._headers:
            sel, tot = self._model.groupState(grp)
            self._drawBox(p, self.headerBoxRect(grp), 0 if not sel else 1 if sel == tot else 2)
            p.setPen(QColor(token('text.primary')))
            bold = QFont(base)
            bold.setBold(True)
            p.setFont(bold)
            p.drawText(r.adjusted(BOX + 14, 0, 0, 0), Qt.AlignmentFlag.AlignVCenter, grp)
            p.setFont(small)
            p.setPen(QColor(token('text.muted')))
            tw = QFontMetrics(bold).horizontalAdvance(grp)
            p.drawText(r.adjusted(BOX + 22 + tw, 0, 0, 0), Qt.AlignmentFlag.AlignVCenter,
                       f'{sel} of {tot}' if sel else str(tot))
        for itemId, r in self._cards:
            item = self._model.item(itemId)
            selected = self._model.isSelected(itemId)
            hovered = itemId == self._hover
            p.setPen(QPen(QColor(token('accent' if selected else 'border')), 2 if selected else 1))
            p.setBrush(QColor(token('selection.bg' if selected else 'bg.elevated')))
            p.drawRoundedRect(r.adjusted(0, 0, -1, -1), 6, 6)
            thumb = thumbnailFor(item)
            area = QRect(r.left() + 4, r.top() + 4, r.width() - 8, THUMB_H)
            scaled = thumb.scaled(area.size(), Qt.AspectRatioMode.KeepAspectRatio,
                                  Qt.TransformationMode.SmoothTransformation)
            p.drawImage(QPoint(area.left() + (area.width() - scaled.width()) // 2,
                               area.top() + (area.height() - scaled.height()) // 2), scaled)
            if selected or hovered:
                self._drawBox(p, self.cardBoxRect(itemId), 1 if selected else 0)
            if hovered:
                for name, ar in self._actionRects(item, r):
                    p.setPen(QPen(QColor(token('border')), 1))
                    p.setBrush(QColor(token('bg.elevated')))
                    p.drawRoundedRect(ar, 4, 4)
                    p.setPen(QColor(token('text.primary')))
                    p.drawText(ar, Qt.AlignmentFlag.AlignCenter, '⧉' if name == 'dup' else '✎')
            fm = QFontMetrics(base)
            p.setFont(base)
            p.setPen(QColor(token('text.primary')))
            p.drawText(QRect(r.left() + 6, r.top() + THUMB_H + 8, r.width() - 12, 18),
                       Qt.AlignmentFlag.AlignVCenter,
                       fm.elidedText(item.name, Qt.TextElideMode.ElideMiddle, r.width() - 12))
            p.setFont(small)
            p.setPen(QColor(token('text.muted')))
            p.drawText(QRect(r.left() + 6, r.top() + THUMB_H + 26, r.width() - 12, 16),
                       Qt.AlignmentFlag.AlignVCenter,
                       QFontMetrics(small).elidedText(item.sub, Qt.TextElideMode.ElideRight, r.width() - 12))
        if not self._cards:
            p.setPen(QColor(token('text.muted')))
            p.setFont(base)
            p.drawText(self.rect().adjusted(PAD, PAD, -PAD, -PAD),
                       Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop,
                       'Nothing to show under this filter.')
        if self._band is not None and self._bandMoved:
            c = QColor(token('accent'))
            p.setPen(QPen(c, 1))
            c.setAlpha(50)
            p.setBrush(c)
            p.drawRect(self._band)
        p.end()

    # -- mouse ---------------------------------------------------------
    def mouseMoveEvent(self, event):
        pos = event.position().toPoint()
        if self._band is not None:
            origin = self._press[2]
            if abs(pos.x() - origin.x()) + abs(pos.y() - origin.y()) > 4:
                self._bandMoved = True
            self._band = QRect(origin, pos).normalized()
            if self._bandMoved:
                hits = [i for i, r in self._cards if r.intersects(self._band)]
                self._model.setBand(hits, self._bandBase)
                self.update()
            return
        kind, ident = self._hit(pos)
        hover = ident if kind in ('card', 'box') or kind.startswith('act:') else None
        if hover != self._hover:
            self._hover = hover
            self.update()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event):
        if self._hover is not None:
            self._hover = None
            self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton:
            return super().mousePressEvent(event)
        self.setFocus(Qt.FocusReason.MouseFocusReason)
        pos = event.position().toPoint()
        kind, ident = self._hit(pos)
        self._press = (kind, ident, pos, _ctrl(event), _shift(event))
        if kind == 'none':
            self._bandBase = self._model.snapshot() if _ctrl(event) else set()
            self._band = QRect(pos, pos)
            self._bandMoved = False
        event.accept()

    def mouseReleaseEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton or self._press is None:
            return super().mouseReleaseEvent(event)
        kind, ident, _pos, ctrl, shift = self._press
        self._press = None
        if self._band is not None:
            self._band = None
            self._bandMoved = False
            self.update()
            return
        now = self._hit(event.position().toPoint())
        if now != (kind, ident):
            return
        if kind == 'hbox':
            self._model.toggleGroup(ident)
        elif kind == 'box':
            self._model.toggle(ident)
        elif kind == 'card':
            self._model.click(ident, ctrl=ctrl, shift=shift)
        elif kind == 'act:dup':
            self.duplicateRequested.emit(ident)
        elif kind == 'act:edit':
            self.editRequested.emit(ident)

    def mouseDoubleClickEvent(self, event):
        kind, ident = self._hit(event.position().toPoint())
        if kind == 'card':
            self.editRequested.emit(ident)

    def contextMenuEvent(self, event):
        kind, ident = self._hit(event.pos())
        if kind in ('card', 'box') or kind.startswith('act:'):
            self.contextRequested.emit(ident, event.globalPos())
            event.accept()

    # -- keyboard ------------------------------------------------------
    def keyPressEvent(self, event: QKeyEvent):
        if event.matches(QKeySequence.StandardKey.SelectAll):
            self._model.selectAll()
            event.accept()
            return
        if event.key() == Qt.Key.Key_Escape and self._model.count():
            self._model.clear()
            event.accept()
            return
        super().keyPressEvent(event)


# ====================================================================== #
# Preview
# ====================================================================== #
def previewInk(s: ExportSettings, clear: bool) -> QColor:
    """Text and axes ink on the preview picture. On the viewport gradient it is
    the theme's text colour (LOOK-10: a fixed light ink vanished on the light
    theme's gradient); on a white or clear picture a dark ink; on a picked
    background colour the old light ink."""
    if s.paper or s.bg == 'white' or clear:
        return QColor('#1e2228')
    if s.bg == 'colour':
        return QColor('#dde1e6')
    return QColor(token('text.primary'))


class ExportPreview(QWidget):
    """Output preview: checkerboard where transparent, dashed crop box, grey trimmed part."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName('results.images.preview.canvas')
        self.setMinimumHeight(170)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self._settings = ExportSettings()
        self._item: Optional[ImageItem] = None
        self._view = VIEW_SIZE

    def setState(self, settings: ExportSettings, item: Optional[ImageItem], view) -> None:
        self._settings, self._item, self._view = settings, item, view
        self.update()

    def contentFraction(self) -> tuple:
        return contentFractionFor(self._item)

    def cropFraction(self) -> list:
        return cropFraction(self._settings, self._view, self.contentFraction())

    def outputSize(self) -> tuple:
        return outputSize(self._settings, self._view, self.contentFraction())

    def _frame(self) -> QRect:
        vw, vh = self._view
        avail = self.rect().adjusted(4, 4, -4, -4)
        scale = min(avail.width() / vw, avail.height() / vh)
        w, h = max(1, int(vw * scale)), max(1, int(vh * scale))
        return QRect(avail.left() + (avail.width() - w) // 2, avail.top() + (avail.height() - h) // 2, w, h)

    def render_image(self, frame: QRect) -> QImage:
        s, item = self._settings, self._item
        w, h = frame.width(), frame.height()
        img = QImage(w, h, QImage.Format.Format_ARGB32_Premultiplied)
        img.fill(Qt.GlobalColor.transparent)
        p = QPainter(img)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        clear = s.clearBackground()
        if clear:
            sq = 8
            a, b = QColor('#ffffff'), QColor('#d9dbe0')
            for yy in range(0, h, sq):
                for xx in range(0, w, sq):
                    p.fillRect(xx, yy, sq, sq, a if (xx // sq + yy // sq) % 2 == 0 else b)
        elif s.bg == 'white' or (s.paper and s.bg == 'screen'):
            p.fillRect(0, 0, w, h, QColor('#ffffff'))
        elif s.bg == 'colour':
            p.fillRect(0, 0, w, h, QColor(s.bgc))
        else:
            from PySide6.QtGui import QLinearGradient
            grad = QLinearGradient(0, 0, 0, h)
            grad.setColorAt(0, QColor(token('viewport.top')))
            grad.setColorAt(1, QColor(token('viewport.bottom')))
            p.fillRect(0, 0, w, h, QBrush(grad))
        ink = previewInk(s, clear)
        frac = lambda r: QRectF(r[0] * w, r[1] * h, (r[2] - r[0]) * w, (r[3] - r[1]) * h)   # noqa: E731
        if item is not None:
            thumb = thumbnailFor(item)
            if item.kind == KIND_FILE:
                scaled = thumb.scaled(w, h, Qt.AspectRatioMode.KeepAspectRatio,
                                      Qt.TransformationMode.SmoothTransformation)
                p.drawImage(QPoint((w - scaled.width()) // 2, (h - scaled.height()) // 2), scaled)
            else:
                box = frac(CONTENT_FRACTION)        # RG-86: the picture keeps its proportions inside the box
                scaled = thumb.scaled(box.size().toSize(), Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
                p.drawImage(QPointF(box.center().x() - scaled.width() / 2, box.center().y() - scaled.height() / 2), scaled)
        if s.legend:
            from PySide6.QtGui import QLinearGradient
            lr = frac(LEGEND_FRACTION)
            grad = QLinearGradient(lr.left(), lr.bottom(), lr.left(), lr.top())
            grad.setColorAt(0, QColor('#3b4cc0'))
            grad.setColorAt(.5, QColor('#dddddd'))
            grad.setColorAt(1, QColor('#b40426'))
            p.fillRect(lr, QBrush(grad))
        p.setPen(ink)
        small = QFont(self.font())
        small.setPointSizeF(max(6.0, small.pointSizeF() - 2))
        p.setFont(small)
        if s.stamp:
            p.drawText(QPoint(int(w * .02), int(h * .08)), 't = 12.0 s')
        if s.title:
            p.drawText(QPoint(int(w * .30), int(h * .08)), s.ttl or (item.name if item else ''))
        if s.axes:
            p.setPen(QPen(ink, 2))
            p.drawLine(int(w * .03), int(h * .94), int(w * .09), int(h * .94))
            p.drawLine(int(w * .03), int(h * .94), int(w * .03), int(h * .80))
        if s.ruler:
            p.setPen(QPen(ink, 2))
            p.drawLine(int(w * .40), int(h * .93), int(w * .52), int(h * .93))
        if s.ann:
            p.setPen(ink)
            p.drawText(QPoint(int(w * .52), int(h * .42)), '<  annotation')
        if s.crop != 'none':
            r = frac(self.cropFraction())
            shade = QColor(0, 0, 0, 120)
            for part in (QRectF(0, 0, w, r.top()), QRectF(0, r.bottom(), w, h - r.bottom()),
                         QRectF(0, r.top(), r.left(), r.height()),
                         QRectF(r.right(), r.top(), w - r.right(), r.height())):
                p.fillRect(part, shade)
            pen = QPen(QColor(token('accent')), 2)
            pen.setStyle(Qt.PenStyle.DashLine)
            p.setPen(pen)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRect(r)
        p.end()
        if s.colour == 'gray':
            img = img.convertToFormat(QImage.Format.Format_Grayscale8)
        elif s.colour == 'mono':
            img = img.convertToFormat(QImage.Format.Format_Grayscale8).convertToFormat(
                QImage.Format.Format_Mono, Qt.ImageConversionFlag.ThresholdDither)
        return img

    def paintEvent(self, event):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(token('bg.base')))
        frame = self._frame()
        p.drawImage(frame.topLeft(), self.render_image(frame))
        p.setPen(QPen(QColor(token('border')), 1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRect(frame.adjusted(0, 0, -1, -1))
        p.end()


class PreviewPanel(QWidget):
    """Header with prev/next, the canvas, and the footer with Export this one / Copy."""

    exportOneRequested = Signal(str)
    copyRequested = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName('results.images.preview')
        self._items: list = []
        self._index = 0
        self._selectedCount = 0
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(3)
        head = QHBoxLayout()
        title = QLabel('<b>Preview</b>')
        head.addWidget(title)
        head.addStretch(1)
        self.prevButton = QToolButton()
        self.prevButton.setObjectName('results.images.preview.prev')
        self.prevButton.setText('◀')
        self.prevButton.setToolTip('Previous selected item')
        self.nextButton = QToolButton()
        self.nextButton.setObjectName('results.images.preview.next')
        self.nextButton.setText('▶')
        self.nextButton.setToolTip('Next selected item')
        self.countLabel = QLabel()
        self.countLabel.setObjectName('results.images.preview.count')
        self.countLabel.setWordWrap(True)
        for w in (self.prevButton, self.countLabel, self.nextButton):
            head.addWidget(w)
        lay.addLayout(head)
        self.canvas = ExportPreview()
        lay.addWidget(self.canvas)
        self.fileLabel = QLabel()
        self.fileLabel.setObjectName('results.images.preview.file')
        self.fileLabel.setWordWrap(True)
        self.sizeLabel = QLabel()
        self.sizeLabel.setObjectName('results.images.preview.size')
        row = QHBoxLayout()
        row.addWidget(self.fileLabel, 1)
        row.addWidget(self.sizeLabel)
        lay.addLayout(row)
        foot = QHBoxLayout()
        self.noteLabel = QLabel()
        self.noteLabel.setWordWrap(True)
        bindMuted(self.noteLabel)
        foot.addWidget(self.noteLabel, 1)
        self.exportOneButton = QPushButton('Export this one')
        self.exportOneButton.setObjectName('results.images.preview.exportOne')
        self.copyButton = QPushButton('Copy')
        self.copyButton.setObjectName('results.images.preview.copy')
        foot.addWidget(self.exportOneButton)
        foot.addWidget(self.copyButton)
        lay.addLayout(foot)
        self.prevButton.clicked.connect(lambda: self.step(-1))
        self.nextButton.clicked.connect(lambda: self.step(1))
        self.exportOneButton.clicked.connect(lambda: self._emit(self.exportOneRequested))
        self.copyButton.clicked.connect(lambda: self._emit(self.copyRequested))

    def _emit(self, signal) -> None:
        item = self.currentItem()
        if item is not None:
            signal.emit(item.id)

    def currentItem(self) -> Optional[ImageItem]:
        if not self._items:
            return None
        self._index = max(0, min(len(self._items) - 1, self._index))
        return self._items[self._index]

    def step(self, delta: int) -> None:
        if self._items:
            self._index = (self._index + delta) % len(self._items)
            self._refreshLabels()

    def showItem(self, itemId) -> None:
        for k, item in enumerate(self._items):
            if item.id == itemId:
                self._index = k
        self._refreshLabels()

    def setItems(self, items, selectedCount: int) -> None:
        current = self.currentItem()
        self._items = list(items)
        self._selectedCount = selectedCount
        if current is not None:
            for k, item in enumerate(self._items):
                if item.id == current.id:
                    self._index = k
        self._refreshLabels()

    def setState(self, settings, view, fileText: str) -> None:
        self._settings, self._view, self._fileText = settings, view, fileText
        self._refreshLabels()

    def _refreshLabels(self) -> None:
        item = self.currentItem()
        many = len(self._items) > 1
        self.prevButton.setVisible(many and self._selectedCount > 1)
        self.nextButton.setVisible(many and self._selectedCount > 1)
        if self._selectedCount > 1:
            self.countLabel.setText(f'{self._index + 1} / {len(self._items)}')
        else:
            self.countLabel.setText('1 selected' if self._selectedCount == 1
                                    else 'nothing selected: showing the first item')
        settings = getattr(self, '_settings', ExportSettings())
        view = getattr(self, '_view', VIEW_SIZE)
        self.canvas.setState(settings, item, view)
        w, h = self.canvas.outputSize()
        clear = settings.clearBackground()
        self.sizeLabel.setText(f'{w} x {h}{" - transparent" if clear else ""}')
        name = item.name if item else ''
        fileText = getattr(self, '_fileText', '')
        if item is not None and hasattr(self, '_settings'):
            fileText = fileNameFor(item, settings, self._index)     # FA-RR2-10: the shown item's name
        self.fileLabel.setText(f'{name} → {fileText}' if item else '')
        self.noteLabel.setText('No crop: the whole view is written.' if settings.crop == 'none'
                               else 'Dashed box: the part that is written. Grey: trimmed.')
        self.exportOneButton.setEnabled(item is not None)
        self.copyButton.setEnabled(item is not None)


# ====================================================================== #
# Export form (XSPEC)
# ====================================================================== #
class _Row:
    def __init__(self, label: str, widget: QWidget, cond=None, sync=None, key: str = '',
                 holder: Optional[QWidget] = None):
        if holder is not None:     # a block that lays itself out (label above, full-width field)
            self.holder, self.label = holder, holder.findChild(QLabel)
            self.widget, self.cond, self.sync, self.key = widget, cond, sync, key
            return
        self.holder = QWidget()
        lay = QHBoxLayout(self.holder)
        lay.setContentsMargins(0, 1, 0, 1)
        self.label = QLabel(label)
        self.label.setFixedWidth(80)        # 132 set the sheet's width alone
        self.label.setWordWrap(True)
        self.label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        lay.addWidget(self.label)
        lay.addWidget(widget, 1)
        self.widget, self.cond, self.sync, self.key = widget, cond, sync, key


class ExportForm(QWidget):
    """The full export spec form. Edits `settings`; `changed` fires after each edit."""

    changed = Signal()
    browseRequested = Signal()
    savePresetRequested = Signal()
    drawRegionRequested = Signal()

    def __init__(self, settings: Optional[ExportSettings] = None, parent=None):
        super().__init__(parent)
        self.setObjectName('results.images.form')
        self.settings = settings or ExportSettings()
        self.settings.fix()
        self.view = VIEW_SIZE
        self.content = CONTENT_FRACTION
        self._rows: list = []
        self._byKey: dict = {}
        self._lay = QVBoxLayout(self)
        self._lay.setContentsMargins(0, 0, 0, 0)
        self._lay.setSpacing(0)
        self._building = True
        self._build()
        self._building = False
        self.refresh()

    # -- plumbing ------------------------------------------------------
    def row(self, key: str) -> Optional[_Row]:
        return self._byKey.get(key)

    def isRowVisible(self, key: str) -> bool:
        r = self._byKey.get(key)
        return r is not None and not r.holder.isHidden()

    def _section(self, title: str) -> None:
        lab = QLabel(f'<b>{title}</b>')
        bindStyle(lab, lambda: f'margin-top: 8px; border-bottom: 1px solid {token("border")};')
        self._lay.addWidget(lab)

    def _add(self, row: _Row) -> _Row:
        self._rows.append(row)
        if row.key:
            self._byKey[row.key] = row
        self._lay.addWidget(row.holder)
        return row

    def _set(self, key: str, value) -> None:
        if self._building:
            return
        setattr(self.settings, key, value)
        if key != 'preset':
            self.settings.preset = 'custom'
        self.settings.fix(pattern=key != 'pattern')   # SCN-01: never rewrite mid-typing
        self.refresh()
        self.changed.emit()

    def _textFinished(self, key: str) -> None:
        """Editing of a text field ended: now the pattern gets its extension."""
        if self._building or key != 'pattern':
            return
        before = self.settings.pattern
        self.settings.fix()
        if self.settings.pattern != before:
            self.refresh()
            self.changed.emit()

    def applyPreset(self, key: str) -> None:
        self.settings.applyPreset(key)
        self.refresh()
        self.changed.emit()

    def setSettings(self, settings: ExportSettings) -> None:
        self.settings = settings
        self.settings.fix()
        self.refresh()
        self.changed.emit()

    def refresh(self) -> None:
        s = self.settings
        for r in self._rows:
            if r.sync is not None:
                r.sync(s)
            if r.cond is not None:
                r.holder.setVisible(bool(r.cond(s)))

    # -- control factories --------------------------------------------
    def _seg(self, label, key, options, cond=None, tip=None):
        box = QWidget()
        lay = WrapRowLayout(box, spacing=2)
        group = QButtonGroup(box)
        group.setExclusive(True)
        buttons = {}
        for value, text in options:
            b = QPushButton(text)
            b.setCheckable(True)
            b.setObjectName(f'results.images.{key}.{value}')
            group.addButton(b)
            lay.addWidget(b)
            buttons[value] = b
            b.clicked.connect(lambda _c=False, v=value: self._set(key, v))
        lay.addStretch(1)

        def sync(s):
            for v, b in buttons.items():
                b.blockSignals(True)
                b.setChecked(getattr(s, key) == v)
                b.blockSignals(False)
        return self._add(_Row(label, box, cond, sync, key))

    def _combo(self, label, key, options, cond=None):
        c = QComboBox()
        c.setObjectName(f'results.images.{key}')
        for value, text in options:
            c.addItem(text, value)
        c.activated.connect(lambda i: self._set(key, c.itemData(i)))

        def sync(s):
            c.blockSignals(True)
            if key == 'fmt':
                c.clear()
                for value, text in FORMATS[s.ftype]:
                    c.addItem(text, value)
            i = c.findData(getattr(s, key))
            c.setCurrentIndex(max(0, i))
            c.blockSignals(False)
        return self._add(_Row(label, c, cond, sync, key))

    def _slider(self, label, key, lo, hi, cond=None):
        box = QWidget()
        lay = QHBoxLayout(box)
        lay.setContentsMargins(0, 0, 0, 0)
        sl = QSlider(Qt.Orientation.Horizontal)
        sl.setObjectName(f'results.images.{key}')
        sl.setRange(lo, hi)
        val = QLabel()
        lay.addWidget(sl, 1)
        lay.addWidget(val)
        sl.valueChanged.connect(lambda v: self._set(key, int(v)))

        def sync(s):
            sl.blockSignals(True)
            sl.setValue(int(getattr(s, key)))
            sl.blockSignals(False)
            val.setText(str(getattr(s, key)))
        return self._add(_Row(label, box, cond, sync, key))

    def _spins(self, label, keys, lo, hi, step, suffix='', cond=None, double=False):
        box = QWidget()
        lay = WrapRowLayout(box)
        spins = {}
        for key in keys:
            sp = QDoubleSpinBox() if double else QSpinBox()
            sp.setObjectName(f'results.images.{key}')
            sp.setRange(lo, hi)
            sp.setSingleStep(step)
            if suffix:
                sp.setSuffix(' ' + suffix)
            lay.addWidget(sp)
            spins[key] = sp
            sp.valueChanged.connect(lambda v, k=key: self._set(k, float(v) if double else int(v)))
        lay.addStretch(1)

        def sync(s):
            for k, sp in spins.items():
                sp.blockSignals(True)
                sp.setValue(getattr(s, k))
                sp.blockSignals(False)
        return self._add(_Row(label, box, cond, sync, keys[0]))

    def _check(self, label, key, text, cond=None):
        c = WrapCheckBox(text)
        c.setObjectName(f'results.images.{key}')
        c.toggled.connect(lambda v: self._set(key, bool(v)))

        def sync(s):
            c.blockSignals(True)
            c.setChecked(bool(getattr(s, key)))
            c.blockSignals(False)
        return self._add(_Row(label, c, cond, sync, key))

    def _checks(self, label, pairs, cond=None):
        box = QWidget()
        lay = WrapRowLayout(box, spacing=8)
        boxes = {}
        for key, text in pairs:
            c = QCheckBox(text)
            c.setObjectName(f'results.images.{key}')
            c.toggled.connect(lambda v, k=key: self._set(k, bool(v)))
            lay.addWidget(c)
            boxes[key] = c
        lay.addStretch(1)

        def sync(s):
            for k, c in boxes.items():
                c.blockSignals(True)
                c.setChecked(bool(getattr(s, k)))
                c.blockSignals(False)
        return self._add(_Row(label, box, cond, sync, pairs[0][0]))

    def _text(self, label, key, placeholder='', cond=None):
        e = QLineEdit()
        e.setObjectName(f'results.images.{key}')
        e.setPlaceholderText(placeholder)
        e.textEdited.connect(lambda t: self._set(key, t))
        e.editingFinished.connect(lambda: self._textFinished(key))

        def sync(s):
            if e.text() != getattr(s, key):
                e.blockSignals(True)
                e.setText(getattr(s, key))
                e.blockSignals(False)
        return self._add(_Row(label, e, cond, sync, key))

    def _pathRow(self, label, key, placeholder=''):
        """Folder field on its own full-width row under its label, Browse at the
        right, the path cut in the middle with the full path as tooltip (UI-F-012)."""
        e = ElidedPathEdit()
        e.setObjectName(f'results.images.{key}')
        e.setPlaceholderText(placeholder)
        e.textEdited.connect(lambda t: self._set(key, t))
        e.editingFinished.connect(lambda: self._textFinished(key))
        b = QPushButton('Browse...')
        b.setObjectName(f'results.images.{key}.browse')
        b.clicked.connect(lambda _c=False: self.browseRequested.emit())

        def sync(s):
            if e.text() != getattr(s, key):
                e.blockSignals(True)
                e.setText(getattr(s, key))
                e.blockSignals(False)
        row = _Row(label, e, None, sync, key, holder=pathBlock(label, e, b))
        self._byKey['browse'] = row
        return self._add(row)

    def _info(self, fn, cond=None, key=''):
        lab = QLabel()
        lab.setWordWrap(True)
        bindMuted(lab)
        lab.setTextFormat(Qt.TextFormat.PlainText)
        lab.setObjectName(f'results.images.info.{key}' if key else 'results.images.info')

        def sync(s):
            lab.setText(fn(s))
        return self._add(_Row('', lab, cond, sync, key or ''))

    def _buttons(self, label, specs, cond=None, key=''):
        box = QWidget()
        lay = WrapRowLayout(box)
        for name, text, fn in specs:
            b = QPushButton(text)
            b.setObjectName(f'results.images.{name}')
            b.clicked.connect(lambda _c=False, f=fn: f())
            lay.addWidget(b)
        lay.addStretch(1)
        return self._add(_Row(label, box, cond, None, key))

    def _color(self, label, key, cond=None):
        from foamflow.view.widgets.colour_field import ColourField
        b = ColourField(getattr(self.settings, key), name=f'results.images.{key}')
        b.colourChanged.connect(lambda c: self._set(key, c.name()))

        def sync(s):
            b.blockSignals(True)
            b.setColour(getattr(s, key))
            b.blockSignals(False)
        return self._add(_Row(label, b, cond, sync, key))

    # -- the XSPEC table ----------------------------------------------
    def _build(self) -> None:
        S = self._section
        S('Preset')
        self._presetRow()
        S('File')
        self._seg('File type', 'ftype', [('raster', 'Raster (pixels)'), ('vector', 'Vector')])
        self._combo('Format', 'fmt', FORMATS['raster'])
        self._seg('Colouring', 'colour', [('colour', 'Colour'), ('gray', 'Grayscale'), ('mono', 'Monochrome')])
        self._seg('Orientation', 'orient', [('landscape', 'Landscape'), ('portrait', 'Portrait')],
                  cond=lambda s: s.fmt in PAGE_FORMATS and s.crop == 'aspect')
        self._slider('JPEG quality', 'jq', 50, 100, cond=lambda s: s.fmt == 'jpg')
        self._slider('PNG compression', 'pngc', 0, 9, cond=lambda s: s.fmt == 'png')
        self._combo('TIFF compression', 'tiffc', [('none', 'None'), ('lzw', 'LZW (lossless)'),
                                                  ('deflate', 'Deflate (lossless)'), ('packbits', 'PackBits')],
                    cond=lambda s: s.fmt == 'tiff')
        self._seg('3D model in a vector file', 'vec3d', [('raster', 'Embedded image'), ('vector', 'Polygons')],
                  cond=lambda s: s.ftype == 'vector')
        self._spins('Embedded image', ['vecres'], 72, 2400, 50, 'DPI',
                    cond=lambda s: s.ftype == 'vector' and s.vec3d == 'raster')
        self._info(lambda s: 'Plots and charts are written as true vectors. A contour on the 3D model is made '
                             'of pixels; Polygons writes every face instead and can reach hundreds of MB.',
                   cond=lambda s: s.ftype == 'vector', key='vectornote')
        S('Size')
        self._seg('Set the size by', 'smode', [('window', 'Window x factor'), ('pixels', 'Pixels'), ('print', 'Print size')])
        self._combo('Size multiplier', 'mult', [(1, 'x1'), (2, 'x2'), (3, 'x3'), (4, 'x4'), (8, 'x8')],
                    cond=lambda s: s.smode == 'window')
        self._spins('Width, height', ['pw', 'ph'], 16, 20000, 10, 'px', cond=lambda s: s.smode == 'pixels')
        self._buttons('Common sizes', [(f'size.{w}x{h}', f'{w}x{h}', lambda w=w, h=h: self._setMany(pw=w, ph=h))
                                       for w, h in ((1280, 720), (1920, 1080), (2560, 1440), (3840, 2160),
                                                    (1080, 1080), (1600, 1200))],
                      cond=lambda s: s.smode == 'pixels', key='commonsizes')
        self._spins('Width', ['mmw'], 10.0, 2000.0, 5.0, 'mm', cond=lambda s: s.smode == 'print', double=True)
        self._buttons('Common widths', [(f'width.{w}', n, lambda w=w: self._setMany(mmw=float(w)))
                                        for w, n in ((85, '1 column 85 mm'), (120, '1.5 column 120 mm'),
                                                     (175, '2 columns 175 mm'), (160, 'A4 text 160 mm'))],
                      cond=lambda s: s.smode == 'print', key='commonwidths')
        self._spins('Resolution', ['dpi'], 72, 2400, 50, 'DPI')
        self._combo('Anti-aliasing', 'aa', [(0, 'Off'), (2, '2x'), (4, '4x'), (8, '8x')])
        self._info(lambda s: describeOutput(s, self.view, self.content), key='output')
        S('Crop')
        self._seg('Crop', 'crop', [('none', 'None'), ('tight', 'Tight to content'), ('aspect', 'Fixed aspect'),
                                   ('custom', 'Region')])
        self._spins('Margin', ['margin'], 0, 500, 2, 'px', cond=lambda s: s.crop in ('tight', 'aspect'))
        self._seg('Aspect', 'aspect', [(k, 'A4 portrait' if k == 'A4' else k) for k in ASPECTS],
                  cond=lambda s: s.crop == 'aspect')
        self._spins('Region (% of view)', ['cx0', 'cy0', 'cx1', 'cy1'], 0.0, 100.0, 1.0, '%',
                    cond=lambda s: s.crop == 'custom', double=True)
        self._buttons('', [('region.draw', 'Draw the region on the model ⌖',
                            self.drawRegionRequested.emit),
                           ('region.full', 'Use the whole view',
                            lambda: self._setMany(cx0=0.0, cy0=0.0, cx1=100.0, cy1=100.0))],
                      cond=lambda s: s.crop == 'custom', key='regionbuttons')
        S('Background')
        self._seg('Background', 'bg', [('screen', 'As on screen'), ('white', 'White'),
                                       ('transparent', 'Transparent'), ('colour', 'Colour')])
        self._color('Colour', 'bgc', cond=lambda s: s.bg == 'colour')
        self._check('White paper', 'paper', 'Dark text, lines and edges on a light background')
        self._check('Remove white', 'rmw', 'Make white and near-white pixels transparent after rendering')
        self._slider('Tolerance', 'rmtol', 0, 60, cond=lambda s: s.rmw)
        self._check('Edges', 'rmsoft', 'Soft edges: fade the alpha near white so there is no white halo',
                    cond=lambda s: s.rmw)
        self._check('Only the outside', 'rmkeep',
                    'Remove only white connected to the image border; white inside the model stays',
                    cond=lambda s: s.rmw)
        self._info(lambda s: 'JPEG and BMP cannot store transparency, so the background is written as white. '
                             'Use PNG, TIFF, SVG or PDF.',
                   cond=lambda s: s.noAlpha() and (s.bg == 'transparent' or s.rmw), key='alphawarn')
        S('On the picture')
        self._checks('Include', [('legend', 'Legend'), ('axes', 'Axes triad'), ('stamp', 'Time stamp'),
                                 ('ann', 'Annotations'), ('title', 'Title'), ('ruler', 'Scale ruler')])
        self._text('Title', 'ttl', '{field} at t = {time} s', cond=lambda s: s.title)
        S('What to export')
        self._combo('Times', 'times', [('current', 'Current time only'), ('all', 'Every written time'),
                                       ('range', 'A range')])
        self._spins('From, to, every', ['tFrom', 'tTo', 'tEvery'], 0.0, 1.0e9, 0.5, 's',
                    cond=lambda s: s.times == 'range', double=True)
        self._combo('Camera', 'cam', [('own', "Each item's saved camera"), ('current', 'The current view for all')])
        S('Where')
        self._pathRow('Folder', 'folder', 'Folder to write into')
        self._text('File names', 'pattern', '{name} {field} {time} {n}')
        self._seg('If the file exists', 'exists', [('number', 'Add a number'), ('overwrite', 'Overwrite'),
                                                   ('ask', 'Ask')])
        self._check('One PDF', 'pdf1', 'Put every selected item on its own page of one PDF',
                    cond=lambda s: s.fmt == 'pdf')
        self._check('Archive', 'zip', 'Also pack the files into one .zip')
        self._afterRow()

    def _presetRow(self) -> None:
        """Start from: the built-in presets, the user's presets, Save as preset..."""
        box = QWidget()
        self._presetLay = WrapRowLayout(box)
        self._presetButtons: dict = {}
        self._add(_Row('Start from', box, None, self._syncPresets, 'preset'))
        self.rebuildPresets()

    def rebuildPresets(self) -> None:
        from foamflow.view.results.workspace import image_recipes as IR
        lay = self._presetLay
        while lay.count():
            w = lay.takeAt(0).widget()
            if w is not None:
                w.deleteLater()
        self._presetButtons = {}
        entries = list(PRESETS.items()) + list(IR.USER_PRESETS.items())
        for key, p in entries:
            b = QPushButton(p['n'])
            b.setObjectName(f'results.images.preset.{key}')
            b.setToolTip(p.get('d', ''))
            b.setCheckable(True)
            b.clicked.connect(lambda _c=False, k=key: self.applyPreset(k))
            lay.addWidget(b)
            self._presetButtons[key] = b
        save = QPushButton('Save as preset…')
        save.setObjectName('results.images.preset.save')
        save.setToolTip('Keep the settings below under a name')
        save.clicked.connect(lambda _c=False: self.savePresetRequested.emit())
        lay.addWidget(save)
        self.savePresetButton = save
        lay.addStretch(1)
        self._syncPresets(self.settings)

    def _syncPresets(self, s) -> None:
        for key, b in getattr(self, '_presetButtons', {}).items():
            b.blockSignals(True)
            b.setChecked(s.preset == key)
            b.blockSignals(False)

    def setRegion(self, x0: float, y0: float, x1: float, y1: float) -> None:
        """Crop to a region given as view fractions (Draw the region on the model)."""
        self._setMany(crop='custom', cx0=round(x0 * 100, 2), cy0=round(y0 * 100, 2),
                      cx1=round(x1 * 100, 2), cy1=round(y1 * 100, 2))

    def _setMany(self, **values) -> None:
        for k, v in values.items():
            setattr(self.settings, k, v)
        self.settings.preset = 'custom'
        self.settings.fix()
        self.refresh()
        self.changed.emit()

    def _afterRow(self) -> None:
        box = QWidget()
        lay = WrapRowLayout(box, spacing=8)
        boxes = {}
        for value, text in (('open', 'Open the folder'), ('clip', 'Copy to the clipboard')):
            c = QCheckBox(text)
            c.setObjectName(f'results.images.after.{value}')
            lay.addWidget(c)
            boxes[value] = c
            c.toggled.connect(lambda on, v=value: self._toggleAfter(v, on))
        lay.addStretch(1)

        def sync(s):
            for v, c in boxes.items():
                c.blockSignals(True)
                c.setChecked(v in s.after)
                c.blockSignals(False)
        self._add(_Row('Afterwards', box, None, sync, 'after'))

    def _toggleAfter(self, value: str, on: bool) -> None:
        after = [a for a in self.settings.after if a != value]
        if on:
            after.append(value)
        self._set('after', after)


# ====================================================================== #
# Sources
# ====================================================================== #
class ViewSource:
    """A Results view to export: its render window plus the SceneManager that
    owns the time stamp and annotations (image_export unwraps ``renderWindow``)."""

    def __init__(self, renderWindow, sceneManager=None):
        self.renderWindow = renderWindow
        self.sceneManager = sceneManager


class WorkspaceImageProvider(QObject):
    """Items and render sources for the page, from the Results workspace.

    Graphics, plots and scenes are read from the workspace object tree; saved
    files from `MediaService`; monitor charts from an optional
    `workspace.imageExportCharts()` hook (list of (id, title, subtitle,
    figure-or-callable)). Rendered output of graphics and scenes is the
    Results viewport's render window.
    """

    changed = Signal()
    announceWrites = True

    _GFX_GROUPS = {'contour': 'Contours', 'vectors': 'Vectors', 'pathlines': 'Pathlines',
                   'mesh': 'Mesh', 'particleTracks': 'Particle Tracks', 'custom': 'Custom'}

    def __init__(self, workspace=None, parent=None):
        super().__init__(parent)
        self._workspace = workspace
        try:
            from foamflow.services.results.media_service import MediaService
            MediaService().mediaChanged.connect(self.changed)
        except Exception:
            logger.debug('images: media signal unavailable', exc_info=True)

    # -- items ---------------------------------------------------------
    def items(self) -> list:
        out = []
        tree = getattr(self._workspace, '_tree', None)
        if tree is not None:
            try:
                from foamflow.view.results.workspace.results_object import ResultsCategory as C
                for ref in tree.refs(C.GRAPHICS):
                    grp = self._GFX_GROUPS.get(ref.kind, 'Custom')
                    out.append(ImageItem('gfx:' + str(ref.uid), ref.title, ref.subtitle, grp,
                                         KIND_GFX, field=ref.subtitle.split(' ')[0] if ref.subtitle else '',
                                         ref=ref))
                for ref in _realPlots(tree.refs(C.PLOTS)):
                    out.append(ImageItem('chart:' + str(ref.uid), ref.title, ref.subtitle, 'Plots',
                                         KIND_CHART, ref=ref))
                for ref in tree.refs(C.SCENES):
                    out.append(ImageItem('scene:' + str(ref.uid), ref.title, ref.subtitle or 'saved scene',
                                         'Scenes', KIND_SCENE, ref=ref))
            except Exception:
                logger.debug('images: tree items unavailable', exc_info=True)
        hook = getattr(self._workspace, 'imageExportCharts', None)
        if callable(hook):
            try:
                for cid, title, sub, source in hook():
                    out.append(ImageItem('chart:' + str(cid), title, sub, 'Monitors and residuals',
                                         KIND_CHART, ref=source))
            except Exception:
                logger.debug('images: chart hook failed', exc_info=True)
        try:
            from foamflow.services.results.media_service import MediaService
            for entry in MediaService().entries():
                if not entry.valid or not entry.kind.startswith('image/') or entry.path.is_dir():
                    continue
                dims = f'{entry.dimensions[0]} x {entry.dimensions[1]} - ' if entry.dimensions else ''
                out.append(ImageItem('file:' + str(entry.uid), entry.name,
                                     f'{dims}{entry.size // 1024} kB', 'Saved files', KIND_FILE,
                                     path=entry.path, ref=entry))
        except Exception:
            logger.debug('images: media items unavailable', exc_info=True)
        return out

    # -- sources -------------------------------------------------------
    def _renderWindow(self):
        viewport = getattr(self._workspace, '_viewport', None)
        view = viewport.currentView() if viewport is not None else None
        if view is None:
            return None
        return view._view.renderer().GetRenderWindow()

    def _currentView(self):
        viewport = getattr(self._workspace, '_viewport', None)
        try:
            return viewport.currentView() if viewport is not None else None
        except Exception:
            return None

    def source(self, item: ImageItem):
        if item.kind == KIND_FILE:
            return item.path
        if item.kind == KIND_CHART:
            ref = item.ref
            payload = getattr(ref, 'payload', ref)
            fig = getattr(payload, 'figure', payload)
            fig = fig() if callable(fig) and not hasattr(fig, 'savefig') else fig
            return fig if hasattr(fig, 'savefig') else None
        window = self._renderWindow()
        if window is None:
            return None
        # the scene comes along so the export can drop the time stamp / annotations (SCN-10)
        return ViewSource(window, getattr(self._currentView(), '_sceneManager', None))

    # -- times (SCN-02) --------------------------------------------------
    def _timeController(self):
        getter = getattr(self._currentView(), 'timeController', None)
        try:
            return getter() if callable(getter) else None
        except Exception:
            logger.debug('images: no time controller', exc_info=True)
            return None

    def timeValues(self) -> list:
        controller = self._timeController()
        out = []
        for t in (controller.times() if controller is not None else []):
            try:
                out.append(float(t))
            except (TypeError, ValueError):
                continue
        return out

    def currentTime(self):
        controller = self._timeController()
        return controller.currentTime() if controller is not None else None

    async def applyTime(self, timeValue) -> None:
        """Load ``timeValue`` on the canvas and wait until it is drawn (the
        controller's own range-recording path, so the clock does not race it)."""
        import asyncio
        controller = self._timeController()
        if controller is None:
            return
        times = self.timeValues()
        if not times:
            return
        index = min(range(len(times)), key=lambda i: abs(times[i] - float(timeValue)))
        if hasattr(controller, 'pause'):
            controller.pause()
        controller.setRangeRecording(True)
        try:
            controller.setIndex(index)
            await controller.applyTime(controller.times()[index])
            while controller.isBusy():
                await asyncio.sleep(0.01)
        finally:
            controller.setRangeRecording(False)

    def prepare(self, item: ImageItem) -> None:
        """Put the item's own graphic on the canvas before it is captured (each
        selected graphic is written, not N copies of whatever is on screen)."""
        self._snapshotView()                       # AH RX P1-11
        if item.kind == KIND_SCENE:
            return self._prepareScene(item)
        viewport = getattr(self._workspace, '_viewport', None)
        uid = getattr(item.ref, 'owner_uid', None)
        if viewport is None or uid is None or not hasattr(viewport, 'showGraphic'):
            return
        try:
            from foamflow.base.graphic.graphics_db import GraphicsDB
            graphic = GraphicsDB().getVisualReport(uid)
            if graphic is None or getattr(graphic, 'polyMesh', None) is None:
                raise RuntimeError('the graphic has no data to show')     # FA-A66-1
            if not hasattr(self, '_shownBefore'):
                self._shownBefore = viewport.currentGraphicUid
            self._eyeOn(graphic)                   # RG-122: a graphic with its eye off gave an empty picture
            viewport.showGraphic(graphic)
            self._followEye(uid)
            self._keepCurrentCamera()
        except Exception as exc:
            # FA-A66-1: never capture whatever else is on screen under this name
            logger.debug('images: could not show %s for export', item.name, exc_info=True)
            raise RuntimeError(f'it could not be put on the canvas ({exc})') from exc

    def finishExport(self) -> None:
        """Bring back the graphic that was on the canvas before the export."""
        self._eyesBack()
        if self._restoreSceneView():               # AH RX P1-11
            self.__dict__.pop('_shownBefore', None)
            return
        if not hasattr(self, '_shownBefore'):
            return
        before = self.__dict__.pop('_shownBefore')
        viewport = getattr(self._workspace, '_viewport', None)
        if before is None or viewport is None or viewport.currentGraphicUid == before:
            return
        try:
            from foamflow.base.graphic.graphics_db import GraphicsDB
            graphic = GraphicsDB().getVisualReport(before)
            if graphic is not None:
                viewport.showGraphic(graphic)
        except Exception:
            logger.debug('images: could not restore the shown graphic', exc_info=True)
            from foamflow.view.results.graphics import results_notice
            results_notice.tell('The shown graphic could not be restored after the export.')

    # -- the eye (RG-122) ----------------------------------------------
    def _eyeOn(self, graphic) -> None:
        """Switch ``graphic`` on for the picture; its own eye comes back in ``_eyesBack`` (nothing is saved)."""
        from foamflow.view.results.graphics import graphic_eye
        if graphic_eye.isShown(graphic):
            return
        self.__dict__.setdefault('_eyesBefore', []).append((graphic, graphic_eye.snapshot(graphic)))
        graphic_eye.setShown(graphic, True)

    def _followEye(self, uid) -> None:
        view = self._currentView()
        if hasattr(view, 'syncGraphicShown'):
            view.syncGraphicShown(uid)

    def _eyesBack(self) -> None:
        from foamflow.view.results.graphics import graphic_eye
        for graphic, state in self.__dict__.pop('_eyesBefore', []):
            graphic_eye.restore(graphic, state)
            self._followEye(graphic.uuid)

    def viewSize(self) -> tuple:
        try:
            window = self._renderWindow()
            if window is not None:
                w, h = window.GetSize()
                if w > 0 and h > 0:
                    return int(w), int(h)
        except Exception:
            logger.debug('images: view size unavailable', exc_info=True)
        return VIEW_SIZE

    def defaultFolder(self) -> str:
        try:
            from foamflow.services.results.media_service import MediaService
            root = MediaService.mediaRoot()
            return str(root) if root is not None else ''
        except Exception:
            return ''

    def mediaRoot(self) -> str:
        return self.defaultFolder()

    # -- saved scenes (AH RX P1-11) ---------------------------------------
    # A scene item was captured from the render window as it stood, so N
    # selected scenes gave N pictures of the live view.  Each scene is now
    # applied (graphics, opacity, camera, look), the page awaits ``settle``
    # (time loads, off-thread filters, a forced redraw), and the view that was
    # on screen before the export comes back in ``finishExport``.
    SETTLE_TIMEOUT_S = 120.0

    def _snapshotView(self) -> None:
        if '_viewBefore' in self.__dict__:
            return
        snap = None
        viewport = getattr(self._workspace, '_viewport', None)
        try:
            if viewport is not None and hasattr(viewport, 'activeGraphicUids'):
                from foamflow.view.results.graphics import scene_tools as st
                uids = list(viewport.activeGraphicUids())
                view = self._currentView()
                try:
                    members = st.captureMembers(view, uids) if view is not None else []
                except Exception:
                    members = []
                if len(members) != len(uids):
                    from foamflow.base.graphic.scene_model import SceneMember
                    members = [SceneMember(uid) for uid in uids]
                camera = viewport.serializeCamera() if hasattr(viewport, 'serializeCamera') else None
                try:
                    look = st.captureLook(view) if view is not None else {}
                except Exception:
                    look = {}
                snap = (members, camera, look)
        except Exception:
            logger.debug('images: the view before the export is unreadable', exc_info=True)
            from foamflow.view.results.graphics import results_notice
            results_notice.tell('The view before the export could not be read, so it will not be put back afterwards.')
        self._viewBefore = snap

    def _prepareScene(self, item: ImageItem) -> None:
        """Put the saved scene on the canvas; raises when it cannot be shown,
        so the item is reported as failed instead of written from the live view."""
        scene = getattr(item.ref, 'payload', None)
        if scene is None or not hasattr(scene, 'members'):
            raise RuntimeError('the saved scene could not be read')
        from foamflow.view.results.workspace.scenes_page import applySceneToWorkspace
        self._sceneApplied = True
        resolve = getattr(self._workspace, '_resolveGraphic', None)
        for member in scene.members if resolve is not None else ():
            graphic = resolve(member.graphicUuid)
            if member.visible and graphic is not None:
                self._eyeOn(graphic)
        applySceneToWorkspace(self._workspace, scene)
        for member in scene.members:
            self._followEye(member.graphicUuid)
            if not member.visible:
                self._workspace._viewport.applyGraphicDisplayProperties(member.graphicUuid, visible=False,
                                                                        opacity=member.opacity)
        wanted = {m.graphicUuid for m in scene.members}
        if wanted:
            viewport = getattr(self._workspace, '_viewport', None)
            shown = set(viewport.activeGraphicUids()) if viewport is not None else set()
            if not wanted & shown:
                raise RuntimeError('none of its graphics could be shown')
        self._keepCurrentCamera()
        self._redraw()

    def _keepCurrentCamera(self) -> None:
        """FA-RR2-7: Camera = "The current view for all" puts the camera that
        was on screen before the export back after an item was put on the canvas
        ("Each item's saved camera" keeps the camera the item brought)."""
        if getattr(self, 'cameraMode', 'own') != 'current':
            return
        snap = self.__dict__.get('_viewBefore')
        camera = snap[1] if snap else None
        viewport = getattr(self._workspace, '_viewport', None)
        if camera and viewport is not None and hasattr(viewport, 'restoreCamera'):
            try:
                viewport.restoreCamera(camera)
            except Exception:
                logger.debug('images: the current camera could not be kept', exc_info=True)

    def _redraw(self) -> None:
        view = self._currentView()
        if view is None:
            return
        try:
            from foamflow.base.render import capture_settle
            capture_settle.settleBeforeCapture()
        except Exception:
            logger.debug('images: settle before capture failed', exc_info=True)
            self._settleErrors = getattr(self, '_settleErrors', 0) + 1   # FA-A66-9
        inner = getattr(view, '_view', None)
        if inner is not None and hasattr(inner, 'refresh'):
            inner.refresh()
        else:
            window = self._renderWindow()
            if window is not None:
                window.Render()

    async def settle(self, timeout=None) -> None:
        """Wait until the applied scene is drawn: no pending time load or
        Results filter job, the async settlers done, then a redraw."""
        import asyncio
        from foamflow.base.render import capture_settle
        from foamflow.view.results.graphics import offthread_jobs
        loop = asyncio.get_running_loop()
        limit = self.SETTLE_TIMEOUT_S if timeout is None else float(timeout)
        deadline = loop.time() + limit
        await asyncio.sleep(0)                     # let a deferred bind or render run
        while True:
            controller = self._timeController()
            drawing = [getattr(c, '_task', None) for c in getattr(self._currentView(), '_controls', {}).values()] \
                + list(getattr(self._currentView(), '_partTasks', ()))
            busy = offthread_jobs.isBusy() or any(t is not None and not t.done() for t in drawing) or bool(
                controller is not None and hasattr(controller, 'isBusy') and controller.isBusy())
            if not busy:
                break
            if loop.time() > deadline:
                raise TimeoutError(f'the view was not drawn within {limit:g} s')
            await asyncio.sleep(0.02)
        await capture_settle.settled()
        self._redraw()

    def _restoreSceneView(self) -> bool:
        """After scenes were applied, put back the graphics, camera and look of
        the view before the export.  False when no scene was applied."""
        applied = self.__dict__.pop('_sceneApplied', False)
        snap = self.__dict__.pop('_viewBefore', None)
        if not applied:
            return False
        viewport = getattr(self._workspace, '_viewport', None)
        if viewport is None or snap is None:
            return True
        members, camera, look = snap
        try:
            from uuid import uuid4
            from foamflow.base.graphic.scene_model import Scene
            from foamflow.view.results.graphics import scene_tools as st
            from foamflow.view.results.workspace.scenes_page import applySceneToWorkspace
            if members:
                applySceneToWorkspace(self._workspace, Scene(
                    uuid=uuid4(), name='before export', members=list(members),
                    cameraJson=st.joinSceneCamera(camera, look)))
            else:
                if hasattr(viewport, 'clear'):
                    viewport.clear()
                if camera:
                    viewport.restoreCamera(camera)
            self._redraw()
        except Exception:
            logger.exception('images: could not restore the view after the export')
            from foamflow.view.results.graphics import results_notice
            results_notice.tell('The view could not be restored after the export.')
        return True


# ====================================================================== #
# The page
# ====================================================================== #
def _defaultExport(spec, source):
    from foamflow.base.render import image_export
    return image_export.export(spec, source)


class ImagesPage(QWidget):
    """Results > Images: gallery, selection bar and export panel."""

    exportFinished = Signal(object)
    editRequested = Signal(str)
    duplicateRequested = Signal(str)

    HINT = ('Click selects · <b>Ctrl</b>+click adds or removes · <b>Shift</b>+click selects a range '
            '· drag on empty space to box-select · <b>Ctrl+A</b> all · <b>Esc</b> none '
            '· right-click for more')

    def __init__(self, workspace=None, provider=None, exportFn: Optional[Callable] = None,
                 parent=None, recipeBackend=None):
        super().__init__(parent)
        self.setObjectName('results.images.page')
        self._workspace = workspace
        self._provider = provider if provider is not None else WorkspaceImageProvider(workspace, self)
        _perFile = exportFn or _defaultExport
        # FA-RR2-9: the archive is made once in _finish, after every file is written
        self._exportFn = lambda spec, src: _perFile(dataclasses.replace(spec, zip=False), src)
        self.askOverwrite: Optional[Callable] = None
        self.openFolderHook: Callable = self._openFolder
        self.clipboardHook: Callable = self._toClipboard
        self.lastStatus = ''
        self.model = SelectionModel(self)
        self._chips: dict = {}

        outer = QVBoxLayout(self)
        outer.setContentsMargins(6, 6, 6, 6)
        outer.setSpacing(6)
        note = QLabel('Everything that can be saved as a picture: graphics, plots, monitor charts, scenes and '
                      'the files already saved. Select what you want and export it in one go.')
        note.setWordWrap(True)
        bindMuted(note)
        outer.addWidget(note)
        self._chipHolder = WrapBox()                # RG-117: whole words, on as many lines as they need
        self._chipRow = WrapRowLayout(self._chipHolder, spacing=4)
        self._chipHolder.setObjectName('results.images.chips')
        self._chipGroup = QButtonGroup(self)
        self._chipGroup.setExclusive(True)
        outer.addWidget(self._chipHolder)
        outer.addWidget(self._buildBar())
        hint = QLabel(self.HINT)
        hint.setObjectName('results.images.hint')
        hint.setWordWrap(True)
        bindMuted(hint)
        outer.addWidget(hint)

        self.scroll = QScrollArea()
        self.scroll.setObjectName('results.images.scroll')
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        body = QWidget()
        bodyLay = QVBoxLayout(body)
        bodyLay.setContentsMargins(0, 0, 0, 0)
        self.gallery = GalleryView(self.model)
        bodyLay.addWidget(self.gallery)
        self._initRecipes(workspace, recipeBackend)
        bodyLay.addWidget(self.recipeEditor)
        bodyLay.addWidget(self._buildExportBox())
        bodyLay.addStretch(1)
        self.scroll.setWidget(body)
        outer.addWidget(self.scroll, 1)
        self.statusLabel = QLabel()
        self.statusLabel.setObjectName('results.images.status')
        self.statusLabel.setWordWrap(True)
        outer.addWidget(self.statusLabel); _addShowFolder(self, outer)

        self.model.changed.connect(self._onSelectionChanged)
        self.gallery.contextRequested.connect(self._popContext)
        self.gallery.editRequested.connect(self._edit)
        self.gallery.duplicateRequested.connect(self._duplicate)
        self.preview.exportOneRequested.connect(lambda i: self.exportItems([self.model.item(i)]))
        self.preview.copyRequested.connect(self.copyToClipboard)
        self.form.changed.connect(self._onFormChanged)
        self.form.browseRequested.connect(self.browseFolder)
        self.form.savePresetRequested.connect(self.savePreset)
        self.form.drawRegionRequested.connect(self.drawRegion)
        self.exportAsMenu.aboutToShow.connect(self._rebuildExportAsMenu)
        if hasattr(self._provider, 'changed'):
            self._provider.changed.connect(self.refresh)
        self.refresh()

    # -- construction --------------------------------------------------
    def _buildBar(self) -> QWidget:
        bar = QFrame()
        bar.setObjectName('results.images.bar')
        bar.setFrameShape(QFrame.Shape.StyledPanel)
        lay = WrapRowLayout(bar)
        lay.setContentsMargins(6, 3, 6, 3)
        self.allBox = QCheckBox('All shown')
        self.allBox.setObjectName('results.images.allShown')
        self.allBox.setToolTip('Ctrl+A')
        self.allBox.clicked.connect(self._allBoxClicked)
        lay.addWidget(self.allBox)
        self.selectButton = QToolButton()
        self.selectButton.setObjectName('results.images.selectMenu')
        self.selectButton.setText('Select ▾')
        self.selectButton.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        chevronInText(self.selectButton)
        self.selectMenu = QMenu(self.selectButton)
        self.selectMenu.setObjectName('results.images.selectMenu.menu')
        for key, text in (('all', 'All shown'), ('none', 'None'), ('inv', 'Invert'), (None, 'By kind'),
                          ('gfx', 'Graphics on the model'), ('chart', 'Plots and monitor charts'),
                          ('scene', 'Scenes'), ('file', 'Saved files'),
                          ('same', 'Same kind as the last clicked')):
            if key is None:
                self.selectMenu.addSeparator()
                continue
            act = self.selectMenu.addAction(text)
            act.setObjectName(f'results.images.select.{key}')
            act.triggered.connect(lambda _c=False, k=key: self.model.selectBy(k))
        self.selectButton.setMenu(self.selectMenu)
        lay.addWidget(self.selectButton)
        self.countLabel = QLabel()
        self.countLabel.setObjectName('results.images.count')
        lay.addWidget(self.countLabel)
        self.clearButton = QPushButton('Clear')
        self.clearButton.setObjectName('results.images.clear')
        self.clearButton.setToolTip('Esc')
        self.clearButton.clicked.connect(self.model.clear)
        lay.addWidget(self.clearButton)
        lay.addStretch(1)
        self.exportAsButton = QToolButton()
        self.exportAsButton.setObjectName('results.images.exportAs')
        self.exportAsButton.setText('Export as ▾')
        self.exportAsButton.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        chevronInText(self.exportAsButton)
        self.exportAsMenu = QMenu(self.exportAsButton)
        self.exportAsMenu.setObjectName('results.images.exportAs.menu')
        for key, preset in PRESETS.items():
            act = self.exportAsMenu.addAction(f'{preset["n"]}  -  {preset["d"]}')
            act.setObjectName(f'results.images.exportAs.{key}')
            act.triggered.connect(lambda _c=False, k=key: self.exportAs(k))
        self.exportAsMenu.addSeparator()
        act = self.exportAsMenu.addAction('With the settings below')
        act.setObjectName('results.images.exportAs.current')
        act.triggered.connect(lambda _c=False: self.exportSelected())
        self.exportAsButton.setMenu(self.exportAsMenu)
        lay.addWidget(self.exportAsButton)
        self.exportButton = QPushButton()
        self.exportButton.setObjectName('results.images.export')
        self.exportButton.setDefault(False)
        self.exportButton.clicked.connect(lambda: self.exportSelected())
        lay.addWidget(self.exportButton)
        return bar

    def _buildExportBox(self) -> QWidget:
        self.exportBox = QGroupBox('Export')
        self.exportBox.setObjectName('results.images.exportBox')
        lay = QVBoxLayout(self.exportBox)
        self.preview = PreviewPanel()
        lay.addWidget(self.preview)
        self.form = ExportForm(self._loadSettings())
        # the form's combos and rows give way to the sheet width
        fitFormsAndCombos(self.form, minChars=8)
        lay.addWidget(self.form)
        # the summary wraps on its own line; the two buttons wrap below it
        self.summaryLabel = QLabel()
        self.summaryLabel.setObjectName('results.images.summary')
        self.summaryLabel.setWordWrap(True)
        lay.addWidget(self.summaryLabel)
        footHolder = QWidget()
        foot = WrapRowLayout(footHolder, spacing=6)
        foot.addStretch(1)
        self.saveSettingsButton = QPushButton('Save settings')
        self.saveSettingsButton.setObjectName('results.images.saveSettings')
        self.saveSettingsButton.clicked.connect(self.saveSettings)
        foot.addWidget(self.saveSettingsButton)
        self.exportButton2 = QPushButton()
        self.exportButton2.setObjectName('results.images.export2')
        self.exportButton2.clicked.connect(lambda: self.exportSelected())
        foot.addWidget(self.exportButton2)
        lay.addWidget(footHolder)
        return self.exportBox

    # -- settings persistence: with the project (ProjectImageStore), else in-process ---
    _SAVED: dict = {}

    def _loadSettings(self) -> ExportSettings:
        stored = self.store.settings() if getattr(self, 'store', None) is not None else None
        # FA-A53-1: a project without saved settings starts from the defaults
        # (its own media folder), never from another project's in-process copy
        persistent = bool(getattr(getattr(self, 'store', None), 'persistent', False))
        data = stored or (None if persistent else ImagesPage._SAVED)
        s = ExportSettings.fromDict(data) if data else ExportSettings()
        if not s.folder:
            s.folder = self._provider.defaultFolder() if hasattr(self._provider, 'defaultFolder') else ''
        return s

    def saveSettings(self) -> None:
        ImagesPage._SAVED = self.form.settings.toDict()
        self.store.setSettings(ImagesPage._SAVED)
        self._status('Export settings saved with the project.' if self.store.persistent
                     else 'Export settings saved for this session (no project is open).')

    # -- state ---------------------------------------------------------
    def settings(self) -> ExportSettings:
        return self.form.settings

    def _viewSize(self) -> tuple:
        return self._provider.viewSize() if hasattr(self._provider, 'viewSize') else VIEW_SIZE

    def refresh(self) -> None:
        self._syncStoreRoot()
        items = self._provider.items()
        for item in items:
            if item.kind == KIND_FILE:
                dropThumbnails(item.id)
        self.model.setItems(items)

    def _rebuildChips(self) -> None:
        wanted = self.model.chipCounts()
        keep = [k for k, *_ in wanted]
        if keep == list(self._chips) and self.model.filterKey() in self._chips:
            pass
        else:
            for b in list(self._chips.values()):
                self._chipGroup.removeButton(b)
                b.deleteLater()
            self._chips = {}
            while self._chipRow.count():
                self._chipRow.takeAt(0)
            for key, label, sel, tot in wanted:
                b = QPushButton()
                b.setCheckable(True)
                b.setFlat(False)
                b.setObjectName(f'results.images.chip.{key}')
                self._chipGroup.addButton(b)
                self._chipRow.addWidget(b)
                b.clicked.connect(lambda _c=False, k=key: self.model.setFilter(k))
                self._chips[key] = b
            if self.model.filterKey() not in self._chips:
                self.model.blockSignals(True)
                self.model.setFilter('all')
                self.model.blockSignals(False)
        for key, label, sel, tot in wanted:
            b = self._chips[key]
            b.setText(f'{label}  {str(sel) + "/" if sel else ""}{tot}')
            b.blockSignals(True)
            b.setChecked(key == self.model.filterKey())
            b.blockSignals(False)

    def chipText(self, key: str) -> str:
        return self._chips[key].text() if key in self._chips else ''

    def countText(self) -> str:
        return self.countLabel.text()

    def _onSelectionChanged(self) -> None:
        self._rebuildChips()
        n, hid = self.model.count(), self.model.hiddenCount()
        self.countLabel.setText(f'{n} selected' + (f' ({hid} not shown)' if hid else ''))
        self.clearButton.setVisible(n > 0)
        self.allBox.blockSignals(True)
        self.allBox.setChecked(self.model.allShownSelected())
        self.allBox.blockSignals(False)
        self._refreshExportState()

    def _onFormChanged(self) -> None:
        self._refreshExportState()

    def counts(self) -> dict:
        timeCount, times, canStep = 1, None, self._canStepTimes()
        if canStep and self.form.settings.times != 'current':
            try:
                times = self._timeList() or []
                timeCount = max(1, len(times))
            except Exception:
                times = None
        return _honestCounts(self._provider, self.form.settings, self.model.selectedItems(), timeCount,
                             times, canStep)

    def _canStepTimes(self) -> bool:
        """The provider can put another written time on the canvas (SCN-02)."""
        p = self._provider
        return hasattr(p, 'timeValues') and (hasattr(p, 'setTime') or hasattr(p, 'applyTime'))

    def _refreshExportState(self) -> None:
        c = self.counts()
        s = self.form.settings
        view = self._viewSize()
        self.form.view = view
        selected = self.model.selectedItems()
        shown = self.model.shown()
        listing = selected or shown[:1]
        self.form.content = contentFractionFor(listing[0] if listing else None)
        self.form.refresh()
        self.exportBox.setTitle(f'Export {c["n"]} selected' if c['n'] else 'Export - select items above')
        text = f'Export {c["files"]} ▸'
        self.exportButton.setText(text)
        self.exportButton.setEnabled(c['n'] > 0); self.exportButton.setVisible(c['n'] > 0)
        self.exportButton2.setText(f'Export {c["files"]} file{"" if c["files"] == 1 else "s"}' if c['n'] else 'Export')
        self.exportButton2.setEnabled(c['n'] > 0)
        self.exportAsButton.setEnabled(True)
        self.summaryLabel.setText(
            f'{c["n"]} item{"" if c["n"] == 1 else "s"}'
            f'{" x " + str(c["nt"]) + " times (graphics and scenes)" if s.times != "current" else ""}'
            f' = {c["files"]} file{"" if c["files"] == 1 else "s"}{" + .zip" if s.zip else ""}')
        first = listing[0] if listing else None
        fileText = fileNameFor(first, s, 0) if first else ''
        self.preview.setItems(listing, c['n'])
        self.preview.setState(s, view, fileText)

    # -- actions on the selection -------------------------------------
    def _allBoxClicked(self, on: bool) -> None:
        if self.model.allShownSelected():
            self.model.deselectShown()
        else:
            self.model.selectAll()

    def _status(self, text: str) -> None:
        self.lastStatus = text
        self.statusLabel.setText(text)

    def exportAs(self, presetKey: str) -> list:
        if not self.model.count():
            self._status('Select at least one item to export.')
            return []
        self.form.applyPreset(presetKey)
        return self.exportSelected()

    def exportSelected(self, *_args) -> list:
        return self.exportItems(self.model.selectedItems())

    def browseFolder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, 'Export folder', self.form.settings.folder)
        if folder:
            self.form._set('folder', folder)

    def exportItems(self, items) -> list:
        items = [i for i in items if i is not None]
        if not items:
            self._status('Select at least one item to export.')
            return []
        if self._exporting:
            self._status('An export is already running.')
            return []
        s = self.form.settings
        view = self._viewSize()
        if cropIsEmpty(s, view):                                   # SCN-23
            self._status('The crop region is empty: give it a width and a height '
                         '(Crop > Region), or choose another crop.')
            return []
        content = contentFractionFor(items[0])
        spec0 = buildSpec(s, '', view, content)
        try:                                       # FA-RR2-7: Camera choice
            self._provider.cameraMode = s.cam
        except AttributeError:
            pass
        folder = Path(s.folder or (self._provider.defaultFolder() if hasattr(self._provider, 'defaultFolder') else '') or '.')
        try:                                                       # SCN-03
            if folder.exists() and not folder.is_dir():
                raise NotADirectoryError(0, 'it is a file, not a folder', str(folder))
            folder.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            self._status(f'Cannot export to the folder {folder}: {_osErrorText(exc)}. '
                         f'Choose another folder.')
            return []
        results, errors, skipped, notes, taken = [], [], [], [], []
        self._provider._settleErrors = 0
        times = self._timeList()
        if s.times != 'current' and times is None:
            notes.append('no written time to step through here (or this view cannot change '
                         'time), so only the current time was written')
        sources, plots = [], []
        for index, item in enumerate(items):
            src = self._provider.source(item)
            if src is None and _savedPlotId(item) is not None:
                plots.append((index, item))                # FF-0760 p3: drawn by the plot generator
            elif src is None:
                skipped.append(item.name)
            else:
                sources.append((index, item, src))


        def runOne(index, item, src, stamp, prepare=True):
            timeText = '' if stamp is None else f'{stamp:g}'
            name = fileNameFor(item, s, index, timeText)
            path = resolveCollision(folder / name, s.exists, self.askOverwrite, taken)
            taken.append(str(path))
            title = spec0.title.replace('{name}', item.name).replace('{field}', item.field)\
                .replace('{time}', timeText)
            spec = dataclasses.replace(spec0, path=str(path), title=title)
            try:
                if prepare and item.kind in (KIND_GFX, KIND_SCENE) and hasattr(self._provider, 'prepare'):
                    self._provider.prepare(item)
                results.append(self._exportFn(spec, src))
                self._recordRecipe(item, results[-1], stamp, spec)
            except Exception as exc:                       # noqa: BLE001
                logger.exception('images: export of %s failed', item.name)
                errors.append(f'{item.name}: {_osErrorText(exc)}')
            else:
                _keepPicture(item, spec, results[-1])

        def finish():
            try:
                if hasattr(self._provider, 'finishExport'):
                    self._provider.finishExport()
                written = [p for r in results for p in getattr(r, 'paths', [])]
                warnings = [w for r in results for w in getattr(r, 'warnings', [])] + notes
                summary = {'results': results, 'paths': written, 'errors': errors,
                           'skipped': skipped, 'warnings': warnings, 'spec': spec0}
                self._finish(summary, folder, s)
            finally:
                self._setBusy(False)

        self._setBusy(True, f'Exporting {self.counts()["files"]} file(s)…')   # SCN-17
        rest = (sources, times, s, spec0, folder, runOne, finish, results, errors)
        if plots:            # RG-119: the saved plots first, then the pictures, then one message for all
            self._savedPlotExport = _startTask(_plotsThenPictures(self, plots, taken, rest))
            return results
        return self._exportPictures(*rest)

    def _exportPictures(self, sources, times, s, spec0, folder, runOne, finish, results, errors) -> list:
        stepped = bool(times) and any(i.kind in (KIND_GFX, KIND_SCENE) for _x, i, _y in sources)
        scenes = any(i.kind == KIND_SCENE for _x, i, _y in sources)   # AH RX P1-11
        if spec0.multiPagePdf and sources and (stepped or scenes):
            # T3-31: one page per item and written time, not the current frame only
            return self._exportPdfPages(sources, times if stepped else None, s, spec0, folder, finish,
                                        results, errors)
        if spec0.multiPagePdf and sources:
            path = None
            try:                   # AH RX P2-04: the file-name set-up is inside the clean-up too
                path = resolveCollision(folder / (Path(fileNameFor(sources[0][1], s, 0)).stem + '.pdf'),
                                        s.exists, self.askOverwrite)
                results.append(self._exportFn(dataclasses.replace(spec0, path=str(path)),
                                              [src for _i, _it, src in sources]))
            except Exception as exc:                       # noqa: BLE001
                logger.exception('images: multi-page export failed')
                errors.append(f'{path.name if path is not None else "PDF"}: {_osErrorText(exc)}')
            except BaseException:
                finish()
                raise
        elif (stepped or ((scenes or any(i.kind == KIND_GFX for _x, i, _y in sources))
                          and hasattr(self._provider, 'settle'))) \
                and not hasattr(self._provider, 'setTime'):
            # RG-212: a graphic is captured after settle too, so its field is set before the picture
            return self._exportTimes(sources, times if stepped else None, runOne, finish, results,
                                     errors=errors)
        else:
            try:
                for index, item, src in sources:
                    stamps = times if (times and item.kind in (KIND_GFX, KIND_SCENE)) else [None]
                    for stamp in stamps:
                        if stamp is not None:
                            self._provider.setTime(stamp)
                        runOne(index, item, src, stamp)
            except BaseException:
                finish()
                raise
        finish()
        return results

    def _exportPdfPages(self, sources, times, s, spec0, folder, finish, results, errors) -> list:
        """T3-31: "One PDF" over several written times.  Every item is
        rendered at every time (a file or chart once) into a private page
        folder, then the pages are bound into one PDF; the folder is removed."""
        from foamflow.base.render.image_export import ExportResult
        try:                       # AH RX P2-04: a failed set-up still ends the export
            path = resolveCollision(folder / (Path(fileNameFor(sources[0][1], s, 0)).stem + '.pdf'),
                                    s.exists, self.askOverwrite)
            pageDir = Path(tempfile.mkdtemp(prefix='.foamflow-pdf-', dir=folder))
        except BaseException as exc:
            logger.exception('images: the PDF could not be set up')
            if isinstance(exc, Exception):
                errors.append(f'PDF: {_osErrorText(exc)}')
            finish()
            if not isinstance(exc, Exception):
                raise
            return results
        pages = []

        def runPage(index, item, src, stamp, prepare=True):
            timeText = '' if stamp is None else f'{stamp:g}'
            title = spec0.title.replace('{name}', item.name).replace('{field}', item.field)                .replace('{time}', timeText)
            page = pageDir / f'page_{len(pages) + 1:05d}.png'
            spec = dataclasses.replace(spec0, path=str(page), fmt='png', vector=False, multiPagePdf=False,
                                       zip=False, afterExport='none', title=title)
            try:
                if prepare and item.kind in (KIND_GFX, KIND_SCENE) and hasattr(self._provider, 'prepare'):
                    self._provider.prepare(item)
                written = self._exportFn(spec, src)
                pages.extend(Path(p) for p in getattr(written, 'paths', []) or [page])
            except Exception as exc:                       # noqa: BLE001
                logger.exception('images: page %s of the PDF failed', item.name)
                errors.append(f'{item.name} {timeText}: {_osErrorText(exc)}')

        def bind():
            try:
                if pages:
                    from PIL import Image
                    images = [Image.open(p).convert('RGB') for p in pages]
                    images[0].save(str(path), format='PDF', resolution=float(spec0.dpi),
                                   save_all=True, append_images=images[1:])
                    for image in images:
                        image.close()
                    results.append(ExportResult(paths=[str(path)], backend='raster'))
            except Exception as exc:                       # noqa: BLE001
                logger.exception('images: binding the PDF failed')
                errors.append(f'{path.name}: {_osErrorText(exc)}')
            finally:
                shutil.rmtree(pageDir, ignore_errors=True)
                finish()

        if not hasattr(self._provider, 'setTime'):
            return self._exportTimes(sources, times, runPage, bind, results, errors=errors)
        try:
            for index, item, src in sources:
                stamps = (times or [None]) if item.kind in (KIND_GFX, KIND_SCENE) else [None]
                for stamp in stamps:
                    if stamp is not None:
                        self._provider.setTime(stamp)
                    runPage(index, item, src, stamp)
        except BaseException:
            bind()
            raise
        bind()
        return results

    def _exportTimes(self, sources, times, runOne, finish, results, errors=None) -> list:
        """SCN-02: every written time (or the range) through the provider's
        async ``applyTime``; the time on the canvas is put back afterwards.
        Runs to completion here when no event loop is running, else as a
        task (the status line and ``exportFinished`` report the outcome)."""
        from foamflow.view.results.workspace import image_recipes as IR
        provider = self._provider

        async def run():
            before = provider.currentTime() if times and hasattr(provider, 'currentTime') else None
            try:
                for index, item, src in sources:
                    if item.kind not in (KIND_GFX, KIND_SCENE):
                        runOne(index, item, src, None)
                        continue
                    if item.kind == KIND_GFX and hasattr(provider, 'prepare'):
                        provider.prepare(item)
                    elif not _sceneApplied(provider, item, errors):   # AH RX P1-11
                        continue
                    for stamp in (times or [None]):
                        if stamp is not None:
                            await provider.applyTime(stamp)
                        if hasattr(provider, 'settle'):         # FF-0760: a graphic too (time load, filters)
                            await provider.settle()     # graphics, time, camera, redraw
                        runOne(index, item, src, stamp, prepare=False)
            finally:
                if before is not None:
                    try:
                        await provider.applyTime(before)
                    except Exception:                      # noqa: BLE001
                        logger.debug('images: could not restore the time', exc_info=True)
                        from foamflow.view.results.graphics import results_notice
                        results_notice.tell('The original time could not be restored after the export; the view may show the last exported time.')

        def failed(exc):
            finish()
            self._status(f'Export stopped: {exc}')

        import asyncio
        cancelled = []

        async def guarded():
            try:
                return await run()
            except asyncio.CancelledError:
                cancelled.append(True)
                finish()                # AH RX P1-11: the prior view and an idle page
                self._status('Export cancelled.')
        self._exportTask = IR.runAsync(guarded(), lambda _v: None if cancelled else finish(), failed)
        return results

    _exporting = False

    def _setBusy(self, on: bool, text: str = '') -> None:
        """SCN-17: a wait cursor and a status line while the GUI thread renders."""
        if on and not self._exporting:
            self._exporting = True
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            if text:
                self._status(text)
                self.statusLabel.repaint()
        elif not on and self._exporting:
            self._exporting = False
            QApplication.restoreOverrideCursor()

    def _timeList(self):
        s = self.form.settings
        if s.times == 'current' or not self._canStepTimes():
            return None
        values = list(self._provider.timeValues())
        if s.times == 'range':
            values = [t for t in values if s.tFrom - 1e-9 <= t <= s.tTo + 1e-9]
            step = max(s.tEvery, 1e-9)
            kept, last = [], None
            for t in values:
                if last is None or t - last >= step - 1e-9:
                    kept.append(t)
                    last = t
            values = kept
        return values or None

    def _finish(self, summary: dict, folder: Path, s: ExportSettings) -> None:
        paths = summary['paths']
        if s.zip and paths:
            import zipfile
            zpath = Path(paths[0]).with_suffix('.zip')
            try:
                with zipfile.ZipFile(zpath, 'w', zipfile.ZIP_DEFLATED) as zf:
                    for p in paths:
                        zf.write(p, arcname=Path(p).name)
                paths = summary['paths'] = [*paths, str(zpath)]
            except OSError as exc:
                summary['errors'].append(f'{zpath.name}: {_osErrorText(exc)}')
        bits = [f'Exported {len(paths)} file{"" if len(paths) == 1 else "s"} to {folder}.']
        if summary['skipped']:
            bits.append('No picture source for: ' + ', '.join(summary['skipped']) + '.')
        if summary['errors']:
            bits.append('Failed: ' + '; '.join(summary['errors']))
        settleErrors = getattr(self._provider, '_settleErrors', 0)
        if settleErrors:
            bits.append(f'{settleErrors} picture(s) were captured before their overlays '
                        f'finished loading and may be incomplete.')
            self._provider._settleErrors = 0
        bits.extend(summary['warnings'][:3])
        self._status(' '.join(bits))
        if getattr(self._provider, 'announceWrites', False):
            try:
                from foamflow.services.results.media_service import MediaService
                root = Path(self._provider.defaultFolder() or '')
                for p in paths:
                    if Path(p).parent == root:
                        MediaService().announce(p)
            except Exception:
                logger.debug('images: announce failed', exc_info=True)
        if paths:
            _offerFolder(self, folder)
            if 'open' in s.after:
                self.openFolderHook(str(folder))
            if 'clip' in s.after:                  # FA-RR2-8: Open + Copy both run
                self.clipboardHook(paths[0])
        self.exportFinished.emit(summary)

    # -- hooks (replaceable in tests) ----------------------------------
    def _openFolder(self, folder: str) -> None:
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices
        QDesktopServices.openUrl(QUrl.fromLocalFile(folder))

    def _toClipboard(self, path: str) -> None:
        img = QImage(path)
        if not img.isNull():
            QApplication.clipboard().setImage(img)

    # -- item actions --------------------------------------------------
    def copyToClipboard(self, itemId: str) -> None:
        item = self.model.item(itemId)
        src = self._provider.source(item) if item else None
        if src is None:
            self._status('Nothing to copy for this item.')
            return
        tmp = Path(tempfile.mkdtemp(prefix='ffcopy_'))
        try:
            s = dataclasses.replace(self.form.settings, ftype='raster', fmt='png', pdf1=False, zip=False,
                                    after=[])
            s.fix()
            spec = dataclasses.replace(buildSpec(s, '', self._viewSize(), contentFractionFor(item)),
                                       path=str(tmp / 'copy.png'), afterExport='none')
            result = _exportPrepared(self._provider, self._exportFn, spec, src, item)   # FF-0760
            self.clipboardHook(result.paths[0] if getattr(result, 'paths', None) else str(tmp / 'copy.png'))
            self._status(f'Copied {item.name} to the clipboard.')
        except Exception as exc:                           # noqa: BLE001
            logger.exception('images: copy failed')
            self._status(f'Could not copy {item.name}: {exc}')
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def copySavedPlotLocal(self, itemId: str):
        """FF-0760 p3: Copy on a saved plot (workspace.images.copy routes it here):
        the plot is drawn by the plot generator, asynchronously; the task is returned."""
        return _startTask(self._copySavedPlot(self.model.item(itemId)))

    async def _copySavedPlot(self, item) -> Optional[str]:
        """FF-0760 p3: a saved plot has no figure until it is drawn; it is drawn by
        results.plots.export_image (PlotsAPI.export_image, a Job, awaited) as a PNG."""
        tmp = Path(tempfile.mkdtemp(prefix='ffcopy_'))
        try:
            written = await _exportSavedPlot(_savedPlotId(item), tmp / 'copy.png', 'png')
            self.clipboardHook(str(written))
            self._status(f'Copied {item.name} to the clipboard.')
            return str(written)
        except Exception as exc:                           # noqa: BLE001
            logger.exception('images: copy of a saved plot failed')
            self._status(f'Could not copy {item.name}: {_savedPlotError(exc)}')
            return None
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    async def _exportSavedPlots(self, plots, folder: Path, s, taken: list, failed=None) -> list:
        """FF-0760 p3: each saved plot is written by results.plots.export_image (the one
        plot generator) into the export folder, in PNG, SVG or PDF.  With ``failed`` the
        caller reports: the reasons go there and no message is shown here (RG-119)."""
        written, errors = [], [] if failed is None else failed
        for index, item in plots:
            if s.fmt not in SAVED_PLOT_FORMATS:
                errors.append(f'{item.name}: a saved plot is written as PNG, SVG or PDF; choose one of '
                              f'those formats (or export it from Plots)')
                continue
            try:
                path = resolveCollision(folder / fileNameFor(item, s, index), s.exists, self.askOverwrite, taken)
                taken.append(str(path))
                written.append(str(await _exportSavedPlot(_savedPlotId(item), path, s.fmt)))
            except Exception as exc:                       # noqa: BLE001
                logger.exception('images: export of saved plot %s failed', item.name)
                errors.append(f'{item.name}: {_savedPlotError(exc)}')
        if failed is not None:
            return written
        bits = [f'Exported {len(written)} saved plot{"" if len(written) == 1 else "s"} to {folder}.']
        if errors:
            bits.append('Failed: ' + '; '.join(errors))
        self._status(' '.join(bits))
        return written

    def _edit(self, itemId: str) -> None:
        self.editRequested.emit(itemId)
        item = self.model.item(itemId)
        if item is not None and item.kind == KIND_FILE:
            self.openRecipe(itemId)
            return
        tree = getattr(self._workspace, '_tree', None)
        ref = getattr(item, 'ref', None)
        uid = getattr(ref, 'uid', None)
        if tree is not None and uid is not None and item.kind != KIND_FILE:
            try:
                tree.selectObject(uid)
            except Exception:
                logger.debug('images: could not select %s', itemId, exc_info=True)

    def _duplicate(self, itemId: str) -> None:
        item = self.model.item(itemId)
        self.duplicateRequested.emit(itemId)
        if item is not None and item.kind == KIND_FILE and item.path is not None:
            target = resolveCollision(item.path.with_name(f'{item.path.stem}-copy{item.path.suffix}'), 'number')
            try:
                shutil.copy2(item.path, target)
                if getattr(self._provider, 'announceWrites', False):
                    from foamflow.services.results.media_service import MediaService
                    MediaService().announce(target)
                else:
                    self.refresh()
                self._status(f'Saved {target.name} as a copy.')
            except OSError as exc:
                self._status(f'Could not copy {item.name}: {exc}')

    def contextMenu(self, itemId: str) -> QMenu:
        """Build the right-click menu (selects the item first when it is not selected)."""
        if not self.model.isSelected(itemId):
            self.model.click(itemId)
        n = self.model.count()
        item = self.model.item(itemId)
        menu = QMenu(self)
        menu.setObjectName('results.images.contextMenu')
        menu.addSection(item.name if item else '')

        def add(name, text, fn):
            act = menu.addAction(text)
            act.setObjectName(f'results.images.ctx.{name}')
            act.triggered.connect(lambda _c=False: fn())
            return act

        add('exportOne', 'Export this one', lambda: self.exportItems([item]))
        add('exportSel', f'Export the {n} selected', self.exportSelected)
        add('asReport', 'Export the selection as: Report', lambda: self.exportAs('report'))
        add('asCutout', 'Export the selection as: Cut-out', lambda: self.exportAs('cutout'))
        menu.addSeparator()
        add('copy', 'Copy to the clipboard', lambda: self.copyToClipboard(itemId))
        add('preview', 'Preview', lambda: self.preview.showItem(itemId))
        add('edit', 'Edit the recipe', lambda: self._edit(itemId))
        add('folder', 'Show in the folder',
            lambda: self.openFolderHook(self.form.settings.folder or ''))
        menu.addSeparator()
        add('same', 'Select all of this kind', lambda: self.model.selectBy('same'))
        add('invert', 'Invert the selection', lambda: self.model.selectBy('inv'))
        return menu

    def _popContext(self, itemId: str, globalPos: QPoint) -> None:
        self.contextMenu(itemId).exec(globalPos)

    # -- keyboard at page level ---------------------------------------
    def keyPressEvent(self, event: QKeyEvent):
        if event.matches(QKeySequence.StandardKey.SelectAll) and not isinstance(
                QApplication.focusWidget(), (QLineEdit, QSpinBox, QDoubleSpinBox)):
            self.model.selectAll()
            event.accept()
            return
        if (event.key() == Qt.Key.Key_Escape and self.model.count()
                and not isinstance(QApplication.focusWidget(), QLineEdit)):
            self.model.clear()
            event.accept()
            return
        super().keyPressEvent(event)

    # -- recipes, user presets, region (WP-H; image_recipes.py) ---------
    def _storeRoot(self):
        fn = getattr(self._provider, 'mediaRoot', None)
        try:
            root = fn() if callable(fn) else None
        except Exception:
            root = None
        return Path(root) if root else None

    def _initRecipes(self, workspace, backend) -> None:
        from foamflow.view.results.workspace import image_recipes as IR
        self.recipeBackend = backend if backend is not None else IR.WorkspaceRecipeBackend(workspace)
        self.store = IR.ProjectImageStore(self._storeRoot())
        IR.USER_PRESETS.clear()
        IR.USER_PRESETS.update(self.store.presets())
        self.askPresetName: Optional[Callable] = None
        self.recipeBusy = False
        self.recipeEditor = IR.RecipeEditor(self.recipeBackend)
        self.recipeEditor.saveAsNewRequested.connect(self.saveRecipeAsNew)
        self.recipeEditor.recreateRequested.connect(self.recreateRecipe)
        self.recipeEditor.showRequested.connect(self.showRecipeOnModel)
        self._overlay = None

    def _syncStoreRoot(self) -> None:
        store = getattr(self, 'store', None)
        if store is None:
            return
        root = self._storeRoot()
        if (root and str(root)) != (store.root and str(store.root)):
            from foamflow.view.results.workspace import image_recipes as IR
            self.store = IR.ProjectImageStore(root)
            IR.USER_PRESETS.clear()
            IR.USER_PRESETS.update(self.store.presets())
            self.form.rebuildPresets()
            self.form.setSettings(self._loadSettings())     # FA-A53-1: also with no saved settings
            self.recipeEditor.close()

    # Save as preset...
    def _askName(self) -> str:
        if self.askPresetName is not None:
            return self.askPresetName() or ''
        from PySide6.QtWidgets import QInputDialog
        text, ok = QInputDialog.getText(self, 'Save as preset', 'Name of the preset:')
        return text if ok else ''

    def savePreset(self, name: Optional[str] = None) -> str:
        """Keep the form's settings under a name; returns the preset key ('' if cancelled)."""
        from foamflow.view.results.workspace import image_recipes as IR
        name = (name if isinstance(name, str) and name else self._askName()).strip()
        if not name:
            return ''
        key, entry = IR.presetFromSettings(name, self.form.settings)
        IR.USER_PRESETS[key] = entry
        self.store.setPreset(key, entry)
        self.form.settings.preset = key
        self.form.rebuildPresets()
        self._rebuildExportAsMenu()
        self._status(f'Preset "{entry["n"]}" saved' + (' with the project.' if self.store.persistent else '.'))
        return key

    def _rebuildExportAsMenu(self) -> None:
        from foamflow.view.results.workspace import image_recipes as IR
        menu = self.exportAsMenu
        for act in list(menu.actions()):
            if act.objectName().startswith('results.images.exportAs.' + IR.USER_PREFIX) or \
                    act.objectName() == 'results.images.exportAs.userSep':
                menu.removeAction(act)
                act.deleteLater()
        if not IR.USER_PRESETS:
            return
        anchor = next((a for a in menu.actions() if a.isSeparator()), None)
        sep = menu.insertSeparator(anchor) if anchor is not None else menu.addSeparator()
        sep.setObjectName('results.images.exportAs.userSep')
        from PySide6.QtGui import QAction
        for key, preset in IR.USER_PRESETS.items():
            act = QAction(f'{preset["n"]}  -  {preset["d"]}', menu)
            act.setObjectName(f'results.images.exportAs.{key}')
            act.triggered.connect(lambda _c=False, k=key: self.exportAs(k))
            if anchor is not None:
                menu.insertAction(anchor, act)
            else:
                menu.addAction(act)

    # Draw the region on the model
    def drawRegion(self):
        from foamflow.view.results.workspace import image_recipes as IR
        target = self.recipeBackend.viewWidget() if self.recipeBackend is not None else None
        if target is None or not target.isVisible():
            target = self.preview
            self._status('The model view is not shown: draw the region on the preview instead.')
        overlay = IR.RegionDrawOverlay(target)
        overlay.regionDrawn.connect(self._regionDrawn)
        self._overlay = overlay
        overlay.start()
        return overlay

    def _regionDrawn(self, x0, y0, x1, y1) -> None:
        self.form.setRegion(x0, y0, x1, y1)
        self._status(f'Region: {x0 * 100:.0f}-{x1 * 100:.0f} % across, {y0 * 100:.0f}-{y1 * 100:.0f} % down.')

    # recipes
    def _recordRecipe(self, item, result, stamp, spec) -> None:
        if item.kind not in (KIND_GFX, KIND_SCENE) or self.recipeBackend is None:
            return
        graphic = None
        ref = getattr(item, 'ref', None)
        uid = getattr(ref, 'owner_uid', None)
        if uid is not None:
            try:
                graphic = self.recipeBackend._graphicFn(uid)
            except Exception:
                graphic = None
        if graphic is None and item.kind == KIND_GFX and uid is not None:
            return
        try:
            recipe = self.recipeBackend.recipeFor(graphic, (spec.widthPx, spec.heightPx), stamp)
        except Exception:
            logger.debug('images: no recipe for %s', item.name, exc_info=True)
            return
        if recipe is None:
            return
        for p in getattr(result, 'paths', []) or []:
            if Path(p).suffix.lower() != '.zip':
                self.store.setRecipe(p, recipe, save=False)
        self.store.save()

    def recipeFor(self, itemId: str):
        item = self.model.item(itemId)
        if item is None or item.path is None:
            return None
        return self.store.recipe(item.path)

    def openRecipe(self, itemId: str):
        """Open "How <file> is made" for a saved file (its stored recipe, or the live graphic's)."""
        item = self.model.item(itemId)
        if item is None or item.kind != KIND_FILE or item.path is None:
            return None
        recipe, note = self.store.recipe(item.path), ''
        if recipe is None:
            from foamflow.view.results.workspace import image_recipes as IR
            size = item.ref.dimensions if getattr(item.ref, 'dimensions', None) else (1920, 1080)
            recipe = self.recipeBackend.recipeFor(None, size) if self.recipeBackend is not None else None
            if recipe is None:
                recipe = IR.ImageRecipe(res=IR.sizeText(*size))
            note = ('No recipe was saved with this picture; these are the settings of the graphic '
                    'on the model now.')
        recipe.file = self.store.keyFor(item.path)
        self._recipeItem = item
        self.recipeEditor.load(recipe, note)
        return recipe

    def _recipeSpec(self, recipe, path: Path):
        s = dataclasses.replace(self.form.settings, after=[], zip=False, pdf1=False, times='current',
                                smode='pixels', crop='none')
        w, h = recipe.size()
        s.pw, s.ph = w, h
        ext = path.suffix.lower().lstrip('.')
        for ftype, formats in FORMATS.items():
            if ext in [f for f, _ in formats]:
                s.ftype, s.fmt = ftype, ext
        s.fix()
        return dataclasses.replace(buildSpec(s, str(path), (w, h), CONTENT_FRACTION), path=str(path),
                                   widthPx=w, heightPx=h, afterExport='none')

    def _runRecipe(self, coro, done, what: str):
        from foamflow.view.results.workspace import image_recipes as IR
        if self.recipeBusy:
            self._status('A recipe is already being rendered.')
            return None
        self.recipeBusy = True
        self.recipeEditor.setBusy(True)

        def finished(value):
            self.recipeBusy = False
            self.recipeEditor.setBusy(False)
            done(value)

        def failed(exc):
            self.recipeBusy = False
            self.recipeEditor.setBusy(False)
            self._status(f'Could not {what}: {exc}')
        return IR.runAsync(coro, finished, failed)

    def _afterWrite(self, paths, recipe) -> None:
        for p in paths:
            self.store.setRecipe(p, recipe, save=False)
        self.store.save()
        dropThumbnails()
        _CONTENT_CACHE.clear()
        if getattr(self._provider, 'announceWrites', False):
            try:
                from foamflow.services.results.media_service import MediaService
                for p in paths:
                    MediaService().announce(p)
            except Exception:
                logger.debug('images: announce failed', exc_info=True)
        else:
            self.refresh()

    def recreateRecipe(self, recipe=None):
        """Re-create: render the edited recipe over the same file."""
        item = getattr(self, '_recipeItem', None)
        recipe = recipe or self.recipeEditor.recipe()
        if item is None or recipe is None:
            return None
        path = Path(item.path)

        def done(result):
            paths = list(getattr(result, 'paths', []) or [])
            self._afterWrite(paths, recipe)
            self.recipeEditor.load(recipe)
            warnings = list(getattr(result, 'warnings', []) or [])[:2]
            self._status(' '.join([f'Re-created {path.name}.'] + warnings))
        return self._runRecipe(self.recipeBackend.render(recipe, self._recipeSpec(recipe, path)),
                               done, f're-create {path.name}')

    def saveRecipeAsNew(self, recipe=None):
        """Save as new image: keep this file, write the edited recipe to the next image-NNNN."""
        from foamflow.view.results.workspace import image_recipes as IR
        item = getattr(self, '_recipeItem', None)
        recipe = recipe or self.recipeEditor.recipe()
        if item is None or recipe is None:
            return None
        folder = Path(item.path).parent
        target = IR.nextImageName(folder, Path(item.path).suffix.lstrip('.').lower() or 'png')
        recipe.created = IR.now()

        def done(result):
            paths = list(getattr(result, 'paths', []) or [])
            self._afterWrite(paths, recipe)
            self._status(f'Saved {Path(paths[0]).name if paths else target.name} as a new image.')
            newItem = next((i for i in self.model.items()
                            if i.path is not None and paths and Path(i.path) == Path(paths[0])), None)
            if newItem is not None:
                self.openRecipe(newItem.id)
        return self._runRecipe(self.recipeBackend.render(recipe, self._recipeSpec(recipe, target)),
                               done, 'save the new image')

    def showRecipeOnModel(self, recipe=None):
        """Show on model: put the recipe on the graphic and keep it (saved to the project)."""
        recipe = recipe or self.recipeEditor.recipe()
        if recipe is None:
            return None
        return self._runRecipe(self.recipeBackend.persist(recipe),
                               lambda _r: self._status(f'{recipe.graphicName or "The graphic"} now shows '
                                                       f'these settings.'), 'show the recipe on the model')


def _presetValues(key: str) -> dict:
    """Values of a built-in or user ("Save as preset...") preset."""
    from foamflow.view.results.workspace.image_recipes import presetEntry
    entry = presetEntry(key)
    if entry is None:
        raise KeyError(key)
    return entry['v']


# ====================================================================== #
# Registry entry (COORDINATION.md M2/M3/M4 addendum)
# ====================================================================== #
def buildPage(workspace) -> QWidget:
    return ImagesPage(workspace)


def registerPages(registry) -> None:
    """Register the Images page for MenuItem.MENU_RESULTS_IMAGES.

    MenuItem is resolved at call time (the navigator is a non-results view
    package, which the W3-B facade guard does not allow to be imported here)."""
    from foamflow.view.main_window.navigator_view import MenuItem
    registry.register(MenuItem.MENU_RESULTS_IMAGES, buildPage)


# Narrow-sheet widgets, imported last so the lines cited above keep their
# numbers; the names are resolved when the classes are built at run time.
from foamflow.view.widgets.narrow_widgets import (  # noqa: E402
    WrapBox, WrapCheckBox, WrapRowLayout, chevronInText, fitFormsAndCombos)


def _sceneApplied(provider, item, errors) -> bool:
    """AH RX P1-11: apply a saved scene through the provider before its capture;
    a scene that cannot be shown is reported, never written from the live view."""
    if not hasattr(provider, 'prepare'):
        return True
    try:
        provider.prepare(item)
        return True
    except Exception as exc:                           # noqa: BLE001
        logger.exception('images: scene %s could not be shown', item.name)
        if errors is not None:
            errors.append(f'{item.name}: {_osErrorText(exc)}')
        return False


# FF-0760: Copy to clipboard puts the item's own graphic / scene on the canvas
# first (the export's ``prepare``) and brings the prior view back after, so it
# never copies whatever else is on screen under the item's name.
SAVED_PLOT_FORMATS = ('png', 'svg', 'pdf')   # PlotsAPI IMAGE_FORMATS (PLT-14)


def _savedPlotId(item) -> Optional[str]:
    """FF-0760 p3: the uuid of the saved plot (PlotDefinition) an Images item stands for."""
    if item is None or item.kind != KIND_CHART:
        return None
    from foamflow.base.plot.plot_definition import PlotDefinition
    payload = getattr(item.ref, 'payload', None)
    return str(payload.uuid) if isinstance(payload, PlotDefinition) else None


async def _exportSavedPlot(plotId: str, path: Path, fmt: str) -> Path:
    """FF-0760 p3 (owner 2026-12-02): a saved plot is drawn by results.plots.export_image
    (PlotsAPI.export_image, PLT-14, a Job) and awaited: one plot code path."""
    from foamflow.commands import current
    receipt = await current().call_async('results.plots.export_image',
                                         {'id_or_data': plotId, 'path': str(path), 'fmt': fmt})
    written = receipt.get('path') if isinstance(receipt, dict) else getattr(receipt, 'path', None)
    return Path(written or path)


def _savedPlotError(exc) -> str:
    text = getattr(exc, 'message', None) or str(exc) or type(exc).__name__
    return f'{text} (open it in Plots to see why, or export it from Plots)'


def _startTask(coro):
    from foamflow.core_utils.tasks import spawn  # AB1.FXQ: held and reported (GH-S8 task hygiene), not bare
    return spawn(coro, name='images.savedPlot')


def _exportPrepared(provider, exportFn, spec, src, item):
    prepared = item.kind in (KIND_GFX, KIND_SCENE) and hasattr(provider, 'prepare')
    try:
        if prepared:
            provider.prepare(item)
        return exportFn(spec, src)
    finally:
        if prepared and hasattr(provider, 'finishExport'):
            provider.finishExport()


# ---------------------------------------------------------------------------
# The command layer (S6-5 part c). The page's actions run as the operations
# workspace.images.* (commands/workspace/image_ops.py) on the live page
# (provider 'images'), used while a project is open; the operations call the
# old bodies, kept as ...Local. Appended at the end so no earlier line moves.
import contextlib as _cmdContext  # noqa: E402

import shiboken6 as _shiboken  # noqa: E402

from foamflow.commands.shell import host as _cmdHost  # noqa: E402
from foamflow.commands.workspace import image_ops as _imgOps  # noqa: E402

_IMG_PART = _imgOps.PART


def _imgCommands(widget) -> bool:
    """Route through the operations: a project is open, ``widget`` belongs to
    the live page and no operation of the page is running already."""
    prov = _cmdHost.attached(_IMG_PART)
    if prov is None or prov._inside or not prov.owns(widget):
        return False
    return _imgOps.store_open()


class ImagesCommandHost:
    """The live Images page, as seen by the command layer. Each method runs
    the page's own body and keeps its return value for the page's slot
    (``_native``)."""

    def __init__(self, page):
        self._page = page
        self._inside = 0
        self._native = None

    def alive(self) -> bool:
        return _shiboken.isValid(self._page)

    def owns(self, widget) -> bool:
        p = self._page
        return any(widget is w for w in (p, getattr(p, 'form', None), getattr(p, 'model', None),
                                         getattr(p, 'preview', None), getattr(p, 'gallery', None),
                                         getattr(p, 'recipeEditor', None)))

    @_cmdContext.contextmanager
    def inside(self):
        self._inside += 1
        try:
            yield
        finally:
            self._inside -= 1

    def _run(self, fn, *a, **k):
        with self.inside():
            value = fn(*a, **k)
        self._native = value
        return value

    # ---- queries
    def _settings(self) -> dict:
        return self._page.form.settings.toDict()

    def _rows(self) -> list:
        form = self._page.form
        return sorted(k for k in form._byKey if form.isRowVisible(k))

    def state(self) -> dict:
        from foamflow.view.results.workspace import image_recipes as IR
        p = self._page
        ed = p.recipeEditor
        recipe = ed.recipe()
        preview = p.preview
        current = preview.currentItem()
        return {
            'items': [{'id': i.id, 'name': i.name, 'field': i.field, 'group': i.grp, 'kind': i.kind,
                       'path': str(i.path) if i.path is not None else None} for i in p.model.items()],
            'filter': p.model.filterKey(), 'chips': [list(c) for c in p.model.chipCounts()],
            'selected': p.model.selectedIds(), 'anchor': p.model.anchor(), 'counts': dict(p.counts()),
            'settings': self._settings(), 'rows': self._rows(),
            'presets': [{'key': k, 'name': v['n'], 'description': v.get('d', ''), 'user': k in IR.USER_PRESETS}
                        for k, v in list(PRESETS.items()) + list(IR.USER_PRESETS.items())],
            'export': {'enabled': p.exportButton.isEnabled(), 'text': p.exportButton2.text(),
                       'title': p.exportBox.title(), 'summary': p.summaryLabel.text()},
            'preview': {'item': current.id if current is not None else None, 'index': preview._index,
                        'count': len(preview._items)},
            'recipe': {'open': ed.isOpen(), 'file': (ed.loaded().file if ed.loaded() is not None else None),
                       'recipe': recipe.toDict() if recipe is not None else None,
                       'note': ed.noteLabel.text(), 'busy': bool(p.recipeBusy)},
            'exporting': bool(p._exporting), 'status': p.lastStatus,
        }

    # ---- c1: the export form
    def setSettings(self, values, editing=False) -> dict:
        form = self._page.form
        values = dict(values)
        if len(values) == 1:
            (key, value), = values.items()
            if key == 'pattern' and not editing and value == form.settings.pattern:
                self._run(form._textFinishedLocal, 'pattern')     # editing ended
            else:
                self._run(form._setLocal, key, value)
                if key == 'pattern' and not editing:
                    self._run(form._textFinishedLocal, 'pattern')
        else:
            self._run(form._setManyLocal, **values)
        return {'settings': self._settings(), 'rows': self._rows()}

    def applyPreset(self, preset) -> dict:
        from foamflow.commands.errors import NotFound
        from foamflow.view.results.workspace.image_recipes import presetEntry
        if presetEntry(preset) is None:
            raise NotFound(f'no preset {preset!r}', field='preset')
        self._run(self._page.form.applyPresetLocal, preset)
        return {'preset': self._page.form.settings.preset, 'settings': self._settings()}

    def savePreset(self, name) -> dict:
        key = self._run(self._page.savePresetLocal, name)
        return {'preset': key, 'persistent': bool(self._page.store.persistent)}

    def saveSettings(self) -> dict:
        self._run(self._page.saveSettingsLocal)
        return {'persistent': bool(self._page.store.persistent)}

    def drawRegion(self) -> dict:
        overlay = self._run(self._page.drawRegionLocal)
        target = getattr(overlay, '_target', None)
        return {'target': 'preview' if target is self._page.preview else 'model'}

    def setRegion(self, x0, y0, x1, y1) -> dict:
        self._run(self._page._regionDrawnLocal, x0, y0, x1, y1)
        return {'settings': self._settings()}


_ImagesPageInitNoCommands = ImagesPage.__init__


def _imagesPageInit(self, *a, **k):
    _ImagesPageInitNoCommands(self, *a, **k)
    _cmdHost.attach(_IMG_PART, ImagesCommandHost(self))


_imagesPageInit.__wrapped__ = _ImagesPageInitNoCommands
ImagesPage.__init__ = _imagesPageInit


def _routeMethod(cls, name: str, op: str, params=lambda self, *a, **k: {}, gate=None, owner=lambda self: self):
    """Route ``cls.name`` through ``op`` when its widget belongs to the live
    page; the old body stays as ``cls.<name>Local``."""
    local = getattr(cls, name)
    setattr(cls, name + 'Local', local)

    def routed(self, *a, **k):
        widget = owner(self)
        if not _imgCommands(widget) or (gate is not None and not gate(self, *a, **k)):
            return local(self, *a, **k)
        prov = _cmdHost.attached(_IMG_PART)
        prov._native = None
        _cmdHost.via(_IMG_PART, op, params(self, *a, **k), lambda: local(self, *a, **k), owner=widget,
                     log=logger)
        native, prov._native = prov._native, None
        return native

    routed.__name__, routed.__wrapped__ = name, local
    routed.__qualname__ = f'{cls.__name__}.{name}'
    setattr(cls, name, routed)


# c1: the export form (its controls end in _set / _setMany / _textFinished /
# applyPreset; the page's Save as preset, Save settings, region tool)
_routeMethod(ExportForm, '_set', 'workspace.images.settings.set',
             lambda self, key, value: {'values': {key: value}, 'editing': key == 'pattern'},
             gate=lambda self, key, value: not self._building)
_routeMethod(ExportForm, '_setMany', 'workspace.images.settings.set', lambda self, **values: {'values': values},
             gate=lambda self, **values: bool(values))
_routeMethod(ExportForm, '_textFinished', 'workspace.images.settings.set',
             lambda self, key: {'values': {'pattern': self.settings.pattern}},
             gate=lambda self, key: not self._building and key == 'pattern')
_routeMethod(ExportForm, 'applyPreset', 'workspace.images.preset.apply', lambda self, key: {'preset': key})
_routeMethod(ImagesPage, 'saveSettings', 'workspace.images.settings.save')
_routeMethod(ImagesPage, 'drawRegion', 'workspace.images.region.draw')
_routeMethod(ImagesPage, '_regionDrawn', 'workspace.images.region.set',
             lambda self, x0, y0, x1, y1: {'x0': x0, 'y0': y0, 'x1': x1, 'y1': y1})

_savePresetLocal = ImagesPage.savePreset
ImagesPage.savePresetLocal = _savePresetLocal


def _routedSavePreset(self, name: Optional[str] = None) -> str:
    """The window asks for the name; the name is the operation's value."""
    if not _imgCommands(self):
        return _savePresetLocal(self, name)
    name = (name if isinstance(name, str) and name else self._askName()).strip()
    if not name:
        return ''
    res = _cmdHost.via(_IMG_PART, 'workspace.images.preset.save', {'name': name},
                       lambda: _savePresetLocal(self, name), owner=self, log=logger)
    return res.get('preset', '') if isinstance(res, dict) else (res or '')


_routedSavePreset.__name__, _routedSavePreset.__wrapped__ = 'savePreset', _savePresetLocal
_routedSavePreset.__qualname__ = 'ImagesPage.savePreset'
ImagesPage.savePreset = _routedSavePreset


# c2: the selection bar, the gallery, the preview and the export buttons.
# The chips, cards, boxes, rubber band, Select, All shown, Clear and the keys
# end in SelectionModel; Previous / Next / Preview in PreviewPanel; the export
# and item buttons in the page's slots.
def _imgItem(page, itemId):
    from foamflow.commands.errors import NotFound
    item = page.model.item(itemId)
    if item is None:
        raise NotFound(f'no item {itemId!r} on the Images page', field='item')
    return item


def _imgSelection(self) -> dict:
    m = self._page.model
    return {'selected': m.selectedIds(), 'filter': m.filterKey(), 'anchor': m.anchor()}


def _imgSetFilter(self, key) -> dict:
    from foamflow.commands.errors import NotFound
    m = self._page.model
    if key != 'all' and key not in m.groups():
        raise NotFound(f'no group {key!r} on the Images page', field='key')
    self._run(m.setFilterLocal, key)
    return self._selection()


def _imgSelectClick(self, item, ctrl=False, shift=False) -> dict:
    _imgItem(self._page, item)
    self._run(self._page.model.clickLocal, item, ctrl=ctrl, shift=shift)
    return self._selection()


def _imgSelectGroup(self, group) -> dict:
    from foamflow.commands.errors import NotFound
    m = self._page.model
    if group not in m.groups():
        raise NotFound(f'no group {group!r} on the Images page', field='group')
    self._run(m.toggleGroupLocal, group)
    return self._selection()


def _imgSelectBy(self, key) -> dict:
    m = self._page.model
    fn = {'all': m.selectAllLocal, 'none': m.clearLocal, 'none_shown': m.deselectShownLocal}.get(key)
    if fn is not None:
        self._run(fn)
    else:
        self._run(m.selectByLocal, key)
    return self._selection()


def _imgSelectSet(self, items) -> dict:
    for itemId in items:
        _imgItem(self._page, itemId)
    self._run(self._page.model.setBandLocal, list(items), ())
    return self._selection()


def _imgPreviewState(self) -> dict:
    preview = self._page.preview
    current = preview.currentItem()
    return {'item': current.id if current is not None else None, 'index': preview._index,
            'count': len(preview._items)}


def _imgPreviewStep(self, delta) -> dict:
    self._run(self._page.preview.stepLocal, delta)
    return self._previewState()


def _imgPreviewShow(self, item) -> dict:
    from foamflow.commands.errors import NotFound
    preview = self._page.preview
    if not any(i.id == item for i in preview._items):
        raise NotFound(f'{item!r} is not among the items the preview shows', field='item')
    self._run(preview.showItemLocal, item)
    return self._previewState()


def _imgExport(self, items=None, preset=None) -> dict:
    from foamflow.commands.errors import NotFound
    from foamflow.view.results.workspace.image_recipes import presetEntry
    page = self._page
    if preset is not None:
        if presetEntry(preset) is None:
            raise NotFound(f'no preset {preset!r}', field='preset')
        results = self._run(page.exportAsLocal, preset)
    else:
        chosen = (page.model.selectedItems() if items is None
                  else [_imgItem(page, i) for i in items])
        results = self._run(page.exportItemsLocal, chosen)
    files = [str(p) for r in (results or []) for p in getattr(r, 'paths', [])]
    return {'files': files, 'status': page.lastStatus, 'exporting': bool(page._exporting)}


def _imgCopy(self, item) -> dict:
    page = self._page
    chosen = _imgItem(page, item)
    saved = page._provider.source(chosen) is None and _savedPlotId(chosen) is not None   # FF-0760 p3
    self._run(page.copySavedPlotLocal if saved else page.copyToClipboardLocal, item)
    return {'status': self._page.lastStatus}


def _imgEditItem(self, item) -> dict:
    _imgItem(self._page, item)
    self._run(self._page._editLocal, item)
    return {'recipe_open': bool(self._page.recipeEditor.isOpen())}


def _imgDuplicateItem(self, item) -> dict:
    from foamflow.commands.errors import PreconditionFailed
    it = _imgItem(self._page, item)
    if it.kind != KIND_FILE or it.path is None:
        # D-S6Bb-c2-1: the page's duplicateRequested has no listener in the app
        raise PreconditionFailed(f'{it.name} is not a saved file: nothing copies it from this page',
                                 reason='not_a_saved_file')
    self._run(self._page._duplicateLocal, item)
    return {'status': self._page.lastStatus}


for _n, _f in (('_selection', _imgSelection), ('setFilter', _imgSetFilter), ('selectClick', _imgSelectClick),
               ('selectGroup', _imgSelectGroup), ('selectBy', _imgSelectBy), ('selectSet', _imgSelectSet),
               ('_previewState', _imgPreviewState), ('previewStep', _imgPreviewStep),
               ('previewShow', _imgPreviewShow), ('export', _imgExport), ('copy', _imgCopy),
               ('editItem', _imgEditItem), ('duplicateItem', _imgDuplicateItem)):
    setattr(ImagesCommandHost, _n, _f)

_routeMethod(SelectionModel, 'setFilter', 'workspace.images.filter.set', lambda self, key: {'key': key or 'all'},
             gate=lambda self, key: not self.signalsBlocked() and (key or 'all') in ('all', *self.groups()))
_routeMethod(SelectionModel, 'click', 'workspace.images.select.click',
             lambda self, itemId, ctrl=False, shift=False: {'item': itemId, 'ctrl': bool(ctrl),
                                                             'shift': bool(shift)},
             gate=lambda self, itemId, ctrl=False, shift=False: self.item(itemId) is not None)
_routeMethod(SelectionModel, 'toggleGroup', 'workspace.images.select.group', lambda self, grp: {'group': grp},
             gate=lambda self, grp: grp in self.groups())
_routeMethod(SelectionModel, 'selectBy', 'workspace.images.select.by', lambda self, key: {'key': key})
_routeMethod(SelectionModel, 'selectAll', 'workspace.images.select.by', lambda self: {'key': 'all'})
_routeMethod(SelectionModel, 'clear', 'workspace.images.select.by', lambda self: {'key': 'none'})
_routeMethod(SelectionModel, 'deselectShown', 'workspace.images.select.by', lambda self: {'key': 'none_shown'})
_routeMethod(SelectionModel, 'setBand', 'workspace.images.select.set',
             lambda self, hitIds, base: {'items': [i.id for i in self._items
                                                   if i.id in set(base) | set(hitIds)]},
             gate=lambda self, hitIds, base: all(self.item(i) is not None for i in set(base) | set(hitIds)))
_routeMethod(PreviewPanel, 'step', 'workspace.images.preview.step', lambda self, delta: {'delta': int(delta)})
_routeMethod(PreviewPanel, 'showItem', 'workspace.images.preview.show', lambda self, itemId: {'item': itemId},
             gate=lambda self, itemId: any(i.id == itemId for i in self._items))
_routeMethod(ImagesPage, 'exportAs', 'workspace.images.export', lambda self, presetKey: {'preset': presetKey})
# items not on the page (built by a caller) are exported by the page's own body
_routeMethod(ImagesPage, 'exportItems', 'workspace.images.export',
             lambda self, items: {'items': [i.id for i in items if i is not None]},
             gate=lambda self, items: all(i is None or self.model.item(i.id) is i for i in items))
_routeMethod(ImagesPage, 'copyToClipboard', 'workspace.images.copy', lambda self, itemId: {'item': itemId},
             gate=lambda self, itemId: self.model.item(itemId) is not None)
_routeMethod(ImagesPage, '_edit', 'workspace.images.item.edit', lambda self, itemId: {'item': itemId},
             gate=lambda self, itemId: self.model.item(itemId) is not None)
_routeMethod(ImagesPage, '_duplicate', 'workspace.images.item.duplicate', lambda self, itemId: {'item': itemId},
             gate=lambda self, itemId: self.model.item(itemId) is not None)


# c3: the recipe box (image_recipes.RecipeEditor). Its fields are read when a
# button is pressed; the buttons end in the page's openRecipe /
# showRecipeOnModel / recreateRecipe / saveRecipeAsNew and the box's close.
def _imgRecipeValues(recipe) -> dict:
    """The box's fields of an edited recipe, as the operations take them."""
    if recipe is None:
        return {}
    data = recipe.toDict()
    return {k: data[k] for k in _imgOps.RECIPE_FIELDS
            if not (isinstance(data.get(k), str) and not data.get(k)) and data.get(k) is not None}


def _imgRecipeState(self) -> dict:
    p = self._page
    ed = p.recipeEditor
    recipe = ed.recipe()
    loaded = ed.loaded()
    return {'open': bool(ed.isOpen()), 'file': loaded.file if loaded is not None else None,
            'recipe': recipe.toDict() if recipe is not None else None,
            'note': ed.noteLabel.text() if ed.noteLabel.isVisibleTo(ed) else '', 'busy': bool(p.recipeBusy),
            'status': p.lastStatus}


def _imgOpenRecipe(self, item) -> dict:
    from foamflow.commands.errors import PreconditionFailed
    it = _imgItem(self._page, item)
    if it.kind != KIND_FILE or it.path is None:
        raise PreconditionFailed(f'{it.name} is not a saved file: it has no recipe', reason='not_a_saved_file')
    self._run(self._page.openRecipeLocal, item)
    return self._recipeState()


def _imgEditedRecipe(self, values, needsFile=False):
    from foamflow.commands.errors import PreconditionFailed
    page = self._page
    ed = page.recipeEditor
    recipe = ed.recipe()
    if recipe is None or not ed.isOpen() or (needsFile and getattr(page, '_recipeItem', None) is None):
        raise PreconditionFailed('no recipe is open in the recipe box', reason='no_recipe')
    values = dict(values or {})
    loaded = ed.loaded()
    if not loaded.plane and ('plane' in values or 'off' in values):
        raise _imgOps.kit.bad('values.plane', 'not_applicable', 'this graphic is not drawn on an axis plane')
    backend = page.recipeBackend
    if 'graphicUid' in values and values['graphicUid'] != recipe.graphicUid:
        names = dict(backend.graphics() if backend is not None else [])
        recipe.graphicName = names.get(values['graphicUid'], values['graphicUid'])
        recipe.component = 0
    if 'field' in values and values['field'] != recipe.field:
        texts = dict(backend.fields() if backend is not None else [])
        recipe.fieldText = texts.get(values['field'], values['field'])
    for key, value in values.items():
        setattr(recipe, key, float(value) if key in ('off', 't') else value)
    return recipe


def _imgRecipeShow(self, values=None) -> dict:
    self._run(self._page.showRecipeOnModelLocal, self._editedRecipe(values))
    return self._recipeState()


def _imgRecipeRecreate(self, values=None) -> dict:
    self._run(self._page.recreateRecipeLocal, self._editedRecipe(values, needsFile=True))
    return self._recipeState()


def _imgRecipeSaveNew(self, values=None) -> dict:
    self._run(self._page.saveRecipeAsNewLocal, self._editedRecipe(values, needsFile=True))
    return self._recipeState()


def _imgRecipeClose(self) -> dict:
    self._run(self._page.recipeEditor.closeLocal)
    return self._recipeState()


for _n, _f in (('_recipeState', _imgRecipeState), ('openRecipe', _imgOpenRecipe),
               ('_editedRecipe', _imgEditedRecipe), ('recipeShow', _imgRecipeShow),
               ('recipeRecreate', _imgRecipeRecreate), ('recipeSaveNew', _imgRecipeSaveNew),
               ('recipeClose', _imgRecipeClose)):
    setattr(ImagesCommandHost, _n, _f)


def _imgRecipeOpen(self) -> bool:
    ed = self.recipeEditor
    return ed.recipe() is not None and ed.isOpen()


_routeMethod(ImagesPage, 'openRecipe', 'workspace.images.recipe.open', lambda self, itemId: {'item': itemId},
             gate=lambda self, itemId: (lambda i: i is not None and i.kind == KIND_FILE and i.path is not None)(
                 self.model.item(itemId)))
_routeMethod(ImagesPage, 'showRecipeOnModel', 'workspace.images.recipe.show',
             lambda self, recipe=None: {'values': _imgRecipeValues(recipe or self.recipeEditor.recipe())},
             gate=lambda self, recipe=None: _imgRecipeOpen(self))
_routeMethod(ImagesPage, 'recreateRecipe', 'workspace.images.recipe.recreate',
             lambda self, recipe=None: {'values': _imgRecipeValues(recipe or self.recipeEditor.recipe())},
             gate=lambda self, recipe=None: _imgRecipeOpen(self) and getattr(self, '_recipeItem', None) is not None)
_routeMethod(ImagesPage, 'saveRecipeAsNew', 'workspace.images.recipe.save_new',
             lambda self, recipe=None: {'values': _imgRecipeValues(recipe or self.recipeEditor.recipe())},
             gate=lambda self, recipe=None: _imgRecipeOpen(self) and getattr(self, '_recipeItem', None) is not None)
from foamflow.view.results.workspace import image_recipes as _imgRecipes  # noqa: E402

_routeMethod(_imgRecipes.RecipeEditor, 'close', 'workspace.images.recipe.close')


# ====================================================================== #
# FF-0403 (D-WIRE, D-DC-R5): the graphic card's hover button "⧉" is the
# graphic's Duplicate (mockup foamflow-layout.html:1196, :2192). It did
# nothing for a graphic: ``_duplicate`` copied saved files only and re-emitted a
# signal nobody receives. A graphic card now duplicates its graphic through the
# workspace's own Duplicate (``ResultsWorkspacePage._queueDuplicateGraphic``, the
# tree and context-menu path, whose commit runs ``workspace.graphic.add``), and
# ``workspace.images.item.duplicate`` takes a graphic item the same way. A
# saved file is copied as before. The button carries the tooltip "Duplicate".
# ====================================================================== #
_duplicateLocal_before_ff0403 = ImagesPage._duplicateLocal


def _graphicDuplicator(page, item):
    """(owner uid, the workspace's duplicate) of a graphic card, or (uid, None)."""
    ref = getattr(item, 'ref', None)
    uid = getattr(ref, 'owner_uid', None) or getattr(ref, 'uid', None)
    queue = getattr(getattr(page, '_workspace', None), '_queueDuplicateGraphic', None)
    return uid, (queue if callable(queue) else None)


def _duplicateFF0403(self, itemId: str) -> None:
    item = self.model.item(itemId)
    if item is None or item.kind != KIND_GFX:
        return _duplicateLocal_before_ff0403(self, itemId)
    self.duplicateRequested.emit(itemId)
    uid, queue = _graphicDuplicator(self, item)
    if uid is None or queue is None:
        logger.debug('images: no Results workspace to duplicate %s', itemId)
        return None
    queue(uid)
    self._status(f'Duplicating {item.name}.')
    return None


ImagesPage._duplicate = _duplicateFF0403
_routeMethod(ImagesPage, '_duplicate', 'workspace.images.item.duplicate', lambda self, itemId: {'item': itemId},
             gate=lambda self, itemId: self.model.item(itemId) is not None)
_imgDuplicateItem_before_ff0403 = ImagesCommandHost.duplicateItem


def _imgDuplicateItemFF0403(self, item) -> dict:
    from foamflow.commands.errors import PreconditionFailed
    it = _imgItem(self._page, item)
    if it.kind != KIND_GFX:
        return _imgDuplicateItem_before_ff0403(self, item)
    uid, queue = _graphicDuplicator(self._page, it)
    if uid is None or queue is None:
        raise PreconditionFailed(f'{it.name}: no Results workspace is open to duplicate the graphic',
                                 reason='no_workspace')
    self._run(self._page._duplicateLocal, item)
    return {'status': self._page.lastStatus, 'graphic': str(uid)}


ImagesCommandHost.duplicateItem = _imgDuplicateItemFF0403
_galleryEvent_before_ff0403 = GalleryView.event


def _galleryEventFF0403(self, event):
    from PySide6.QtCore import QEvent
    if event.type() == QEvent.Type.ToolTip:
        from PySide6.QtWidgets import QToolTip
        kind, _ident = self._hit(event.pos())
        if kind == 'act:dup':
            QToolTip.showText(event.globalPos(), self.tr('Duplicate'), self)
            return True
    return _galleryEvent_before_ff0403(self, event)


GalleryView.event = _galleryEventFF0403


# GW.6 lane E (widget audit 2026-12-07, results_ws/45, owner approved): the Export form in
# workflow order -- Start from, What and where, File, Size (open), then Crop, Background and
# On the picture (closed, the current choice in each header) -- shorter row labels, the
# gallery hint in the gallery's tooltip, and the summary + Save settings + Export bar pinned
# under the scroll area.  Every row, key, objectName and setting stays; a row's cond still
# hides it exactly as before (isRowVisible unchanged).  Appended so no cited line moves.
_GW6_GROUPS = (('whatwhere', 'What and where', ('What to export', 'Where'), True),
               ('file', 'File', ('File',), True),
               ('size', 'Size', ('Size',), True),
               ('crop', 'Crop', ('Crop',), False),
               ('background', 'Background', ('Background',), False),
               ('picture', 'On the picture', ('On the picture',), False))
_GW6_LABELS = {'smode': 'Size by', 'pngc': 'Compression', 'tiffc': 'Compression', 'vec3d': '3D model'}
_GW6_INCLUDE = ('legend', 'axes', 'stamp', 'ann', 'title', 'ruler')


def _gw6FormRegroup(form) -> None:
    from foamflow.view.widgets.collapsible_group import CollapsibleGroup
    lay = form._lay
    blocks: dict = {}
    current = None
    for i in range(lay.count()):
        w = widgetAt(lay, i)
        if w is None:
            continue
        if isinstance(w, QLabel) and w.text().startswith('<b>') and w.text().endswith('</b>'):
            current = w.text()[3:-4]
            blocks.setdefault(current, [])
            w.hide()
            continue
        blocks.setdefault(current, []).append(w)
    for ws in blocks.values():
        for w in ws:
            lay.removeWidget(w)
    for w in blocks.get('Preset', []):
        lay.addWidget(w)
    form._gw6Groups = {}
    for key, title, sources, opened in _GW6_GROUPS:
        group = CollapsibleGroup(title, f'results.images.section.{key}')
        body = QWidget()
        bl = QVBoxLayout(body)
        bl.setContentsMargins(0, 0, 0, 0)
        bl.setSpacing(0)
        for src in sources:
            for w in blocks.get(src, []):
                bl.addWidget(w)
        group.setBodyWidget(body)
        group.body().layout().setContentsMargins(0, 0, 0, 0)
        group.setCollapsed(not opened)
        lay.addWidget(group)
        form._gw6Groups[key] = group
    for key, text in _GW6_LABELS.items():
        row = form._byKey.get(key)
        if row is not None and row.label is not None:
            row.label.setText(text)
    _gw6FormTitles(form)


def _gw6FormTitles(form) -> None:
    groups = getattr(form, '_gw6Groups', None)
    if not groups:
        return
    s = form.settings
    colour = {'colour': 'colour', 'gray': 'grayscale', 'mono': 'monochrome'}.get(s.colour, s.colour)
    try:
        w, h = outputSize(s, form.view, form.content)
        size = f'{w} × {h} px'
    except Exception:
        size = ''
    crop = {'none': 'none', 'tight': 'tight to content', 'aspect': f'fixed aspect {s.aspect}',
            'custom': 'region'}.get(s.crop, s.crop)
    bg = {'screen': 'as on screen', 'white': 'white', 'transparent': 'transparent',
          'colour': f'colour {s.bgc}'}.get(s.bg, s.bg)
    if s.rmw:
        bg += ', remove white'
    on = sum(1 for k in _GW6_INCLUDE if getattr(s, k, False))
    titles = {'file': f'File — {s.fmt.upper()}, {colour}',
              'size': f'Size — {size}' if size else 'Size',
              'crop': f'Crop — {crop}', 'background': f'Background — {bg}',
              'picture': f'On the picture — {on} of {len(_GW6_INCLUDE)}'}
    for key, title in titles.items():
        group = groups.get(key)
        if group is not None and group._title != title:
            group._title = title
            group._toggle.setText(title)
            group._elideTitle()


def _gw6PageRegroup(page) -> None:
    hint = page.findChild(QLabel, 'results.images.hint')
    if hint is not None:
        page.gallery.setToolTip(re.sub(r'<[^>]+>', '', page.HINT))
        hint.hide()
    outer = page.layout()
    pinned = QFrame()
    pinned.setObjectName('results.images.pinnedBar')
    pinned.setFrameShape(QFrame.Shape.StyledPanel)
    pl = QVBoxLayout(pinned)
    pl.setContentsMargins(6, 3, 6, 3)
    pl.setSpacing(2)
    foot = page.saveSettingsButton.parentWidget()
    for w in (page.summaryLabel, foot):
        w.parentWidget().layout().removeWidget(w)
        pl.addWidget(w)
    outer.insertWidget(outer.indexOf(page.scroll) + 1, pinned)
    page._gw6Pinned = pinned


_ExportFormInitNoGw6 = ExportForm.__init__
_ExportFormRefreshNoGw6 = ExportForm.refresh
_ImagesPageInitNoGw6 = ImagesPage.__init__


def _exportFormInitGw6(self, *args, **kwargs):
    _ExportFormInitNoGw6(self, *args, **kwargs)
    try:
        _gw6FormRegroup(self)
    except Exception:
        logging.getLogger(__name__).exception('images export form regroup failed')


def _exportFormRefreshGw6(self):
    _ExportFormRefreshNoGw6(self)
    _gw6FormTitles(self)


def _imagesPageInitGw6(self, *args, **kwargs):
    _ImagesPageInitNoGw6(self, *args, **kwargs)
    try:
        _gw6PageRegroup(self)
    except Exception:
        logging.getLogger(__name__).exception('images page regroup failed')


for _cls, _name, _fn, _orig in ((ExportForm, '__init__', _exportFormInitGw6, _ExportFormInitNoGw6),
                                (ExportForm, 'refresh', _exportFormRefreshGw6, _ExportFormRefreshNoGw6),
                                (ImagesPage, '__init__', _imagesPageInitGw6, _ImagesPageInitNoGw6)):
    _fn.__name__ = _name
    _fn.__qualname__ = f'{_cls.__name__}.{_name}'
    _fn.__wrapped__ = _orig
    from functools import update_wrapper; update_wrapper(_fn, _orig)   # keep annotations (FF-0770)
    setattr(_cls, _name, _fn)
del _cls, _name, _fn, _orig


# ---- R11.26: one true number, a link to the folder, a picture for every contour (RG-105, 119, 121) ----
def _realPlots(refs) -> list:
    """The plots of the case.  The object list also holds one line per KIND of
    plot, which only opens the plot page: nothing can be drawn from it."""
    return [ref for ref in refs if getattr(ref, 'payload', ref) is not None]


def _honestCounts(provider, s, items, timeCount, times, canStep) -> dict:
    """``exportCounts`` over what can really be written (RG-119): a saved plot is
    one file of its own, in the formats a plot has; a chart with nothing to draw is none."""
    pictures, plots = [], 0
    for item in items:
        if item.kind != KIND_CHART:
            pictures.append(item)
        elif _savedPlotId(item) is not None:
            plots += s.fmt in SAVED_PLOT_FORMATS
        elif provider.source(item) is not None:
            pictures.append(item)
    counts = exportCounts(s, pictures, timeCount, times=times, canStep=canStep)
    counts['n'] = len(items)
    counts['files'] += plots
    return counts


async def _plotsThenPictures(page, plots, taken, rest) -> None:
    """RG-119: saved plots and pictures are one export with one message."""
    from types import SimpleNamespace
    _sources, _times, s, _spec, folder, _runOne, finish, results, errors = rest
    try:
        written = await page._exportSavedPlots(plots, folder, s, taken, errors)
        results.append(SimpleNamespace(paths=written, warnings=[]))
    except BaseException:
        finish()
        raise
    page._exportPictures(*rest)


def _addShowFolder(page, outer) -> None:
    page.showFolderButton = button = QPushButton('Show in folder')
    button.setObjectName('results.images.showFolder')
    button.setToolTip('Open the folder that holds the files just written.')
    button.setVisible(False)
    page._writtenFolder = ''
    button.clicked.connect(lambda _c=False: page.showWrittenFolder())
    row = QHBoxLayout()
    row.addWidget(button)
    row.addStretch(1)
    outer.addLayout(row)


def _showWrittenFolder(self) -> bool:
    """Show in folder: the folder of the files just written (RG-121), in the file manager."""
    folder = getattr(self, '_writtenFolder', '')
    if not folder:
        return False
    self.openFolderHook(folder)
    return True


ImagesPage.showWrittenFolder = _showWrittenFolder
_routeMethod(ImagesPage, 'showWrittenFolder', 'workspace.images.show_in_folder')
ImagesCommandHost.showWrittenFolder = lambda self: {'shown': bool(self._run(self._page.showWrittenFolderLocal))}


def _offerFolder(page, folder) -> None:
    """RG-121: a button to click; the folder window no longer opens by itself in front of FoamFlow."""
    button = getattr(page, 'showFolderButton', None)
    if button is not None:
        page._writtenFolder = str(folder)
        button.setVisible(True)


def _keepPicture(item, spec, result) -> None:
    """RG-105: a graphic that was just written as a picture also has one in the gallery."""
    if item.kind != KIND_GFX or getattr(spec, 'vector', False):
        return
    from foamflow.view.results.workspace import saved_thumbs
    for path in list(getattr(result, 'paths', None) or [])[:1]:
        image = saved_thumbs.decodeScaled(path)
        if image is not None and saved_thumbs.storeThumb(item.id, image):
            dropThumbnails(item.id)
