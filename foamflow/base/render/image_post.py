#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Raster post-processing for image export (WP-27b, N-30). No Qt imports.

Every function takes a ``PIL.Image.Image`` and returns a NEW image; inputs are
never modified. Colours are ``(r, g, b)`` tuples or ``'#rrggbb'`` strings.

Error policy: an operation that cannot do what it was asked raises
``ImagePostError`` (a ``ValueError``) with a user-facing message instead of
silently returning something else. In particular ``crop_tight`` on an image
with nothing but background raises, because there is no box to crop to.
"""
from __future__ import annotations

from typing import Optional, Sequence, Tuple, Union

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from foamflow.core_utils.atomic_io import atomic_path

Color = Union[str, Sequence[int]]
MM_PER_INCH = 25.4


class ImagePostError(ValueError):
    """A post-processing step could not be applied."""


# ====================================================================== #
# Helpers
# ====================================================================== #
def parse_color(color: Color) -> Tuple[int, int, int]:
    if isinstance(color, str):
        text = color.strip().lstrip('#')
        if len(text) == 3:
            text = ''.join(ch * 2 for ch in text)
        if len(text) != 6:
            raise ImagePostError(f'Not a colour: {color!r}')
        try:
            return tuple(int(text[i:i + 2], 16) for i in (0, 2, 4))  # type: ignore
        except ValueError as exc:
            raise ImagePostError(f'Not a colour: {color!r}') from exc
    rgb = tuple(int(c) for c in color)[:3]
    if len(rgb) != 3 or any(c < 0 or c > 255 for c in rgb):
        raise ImagePostError(f'Not a colour: {color!r}')
    return rgb  # type: ignore


def mm_to_px(mm: float, dpi: int) -> int:
    """Print length in millimetres at ``dpi`` to whole pixels (rounded, >= 1)."""
    if dpi <= 0:
        raise ImagePostError('DPI must be positive')
    if mm <= 0:
        raise ImagePostError('Print size must be positive')
    return max(1, int(round(mm / MM_PER_INCH * dpi)))


def px_to_mm(px: int, dpi: int) -> float:
    if dpi <= 0:
        raise ImagePostError('DPI must be positive')
    return px / dpi * MM_PER_INCH


def print_size_px(widthMm: float, heightMm: float, dpi: int) -> Tuple[int, int]:
    return mm_to_px(widthMm, dpi), mm_to_px(heightMm, dpi)


def _rgba(img: Image.Image) -> np.ndarray:
    return np.array(img.convert('RGBA'), dtype=np.uint8)


def _from_rgba(arr: np.ndarray, like: Optional[Image.Image] = None) -> Image.Image:
    return Image.fromarray(arr.astype(np.uint8), 'RGBA')


# ====================================================================== #
# Crop
# ====================================================================== #
def content_bbox(img: Image.Image, bg_rgb: Optional[Color] = None,
                 tol: int = 0) -> Optional[Tuple[int, int, int, int]]:
    """Box (x0, y0, x1, y1), x1/y1 exclusive, of pixels that differ from the
    background by more than ``tol`` in any channel. With no ``bg_rgb`` and an
    alpha channel that is not fully opaque, content means alpha > tol;
    otherwise the top-left pixel is taken as the background.
    None when the image holds no content."""
    arr = _rgba(img)
    alpha = arr[..., 3]
    if bg_rgb is None and img.mode in ('RGBA', 'LA') and int(alpha.min()) < 255:
        mask = alpha > tol
    else:
        bg = parse_color(bg_rgb) if bg_rgb is not None else tuple(int(v) for v in arr[0, 0, :3])
        diff = np.abs(arr[..., :3].astype(np.int16) - np.array(bg, dtype=np.int16)).max(axis=2)
        mask = diff > tol
    ys, xs = np.nonzero(mask)
    if xs.size == 0:
        return None
    return int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1


def crop_tight(img: Image.Image, margin: int = 0, bg_rgb: Optional[Color] = None,
               tol: int = 0) -> Image.Image:
    """Crop to the non-background pixels plus ``margin`` px (clamped to the
    image). Raises ``ImagePostError`` when the whole image is background."""
    box = content_bbox(img, bg_rgb, tol)
    if box is None:
        raise ImagePostError('Tight crop found no content: the image is a single '
                             'background colour')
    m = max(0, int(margin))
    x0, y0, x1, y1 = box
    x0, y0 = max(0, x0 - m), max(0, y0 - m)
    x1, y1 = min(img.width, x1 + m), min(img.height, y1 + m)
    return img.crop((x0, y0, x1, y1))


def crop_aspect(img: Image.Image, ratio: float, anchor: str = 'center') -> Image.Image:
    """Largest sub-box of width/height == ``ratio`` (to the nearest pixel),
    anchored 'center' | 'top-left'."""
    if ratio <= 0:
        raise ImagePostError('Aspect ratio must be positive')
    w, h = img.size
    if w / h > ratio:
        nw, nh = max(1, int(round(h * ratio))), h
    else:
        nw, nh = w, max(1, int(round(w / ratio)))
    if anchor == 'top-left':
        x0 = y0 = 0
    else:
        x0, y0 = (w - nw) // 2, (h - nh) // 2
    return img.crop((x0, y0, x0 + nw, y0 + nh))


def _corner_fill(img: Image.Image) -> Tuple[int, int, int, int]:
    """The background to pad with: the top-left pixel (alpha kept)."""
    return tuple(int(v) for v in img.convert('RGBA').getpixel((0, 0)))  # type: ignore


def place_box(img: Image.Image, box: Tuple[int, int, int, int],
              fill: Optional[Sequence[int]] = None) -> Image.Image:
    """``img`` seen through ``box`` (x1/y1 exclusive), which may reach past the
    image: the part outside is padded with ``fill`` (default: the top-left
    pixel), so nothing is clamped and the box size is exact (SCN-13)."""
    x0, y0, x1, y1 = (int(v) for v in box)
    if x1 <= x0 or y1 <= y0:
        raise ImagePostError(f'Box {tuple(box)} is empty')
    base = img.convert('RGBA')
    if x0 >= 0 and y0 >= 0 and x1 <= base.width and y1 <= base.height:
        return base.crop((x0, y0, x1, y1))
    out = Image.new('RGBA', (x1 - x0, y1 - y0),
                    tuple(fill) if fill is not None else _corner_fill(base))
    out.paste(base, (-x0, -y0))
    return out


def crop_aspect_around(img: Image.Image, ratio: float, margin: int = 0,
                       tol: int = 0) -> Image.Image:
    """Fixed aspect AROUND the content (as the form's preview draws it): the
    content box plus ``margin`` is widened or heightened to ``ratio`` about
    its centre; a box taller or wider than the picture is padded, never
    clamped.  A picture with no content falls back to `crop_aspect`."""
    if ratio <= 0:
        raise ImagePostError('Aspect ratio must be positive')
    box = content_bbox(img, None, tol)
    if box is None:
        return crop_aspect(img, ratio)
    m = max(0, int(margin))
    x0, y0, x1, y1 = box[0] - m, box[1] - m, box[2] + m, box[3] + m
    w, h = x1 - x0, y1 - y0
    if w / h < ratio:
        w = h * ratio
    else:
        h = w / ratio
    cx, cy = (x0 + x1) / 2.0, (y0 + y1) / 2.0
    nw, nh = max(1, int(round(w))), max(1, int(round(h)))
    bx, by = int(round(cx - nw / 2.0)), int(round(cy - nh / 2.0))
    return place_box(img, (bx, by, bx + nw, by + nh))


def pad_to(img: Image.Image, widthPx: int, heightPx: int,
           fill: Optional[Sequence[int]] = None) -> Image.Image:
    """Centre ``img`` on a ``widthPx`` x ``heightPx`` canvas (letterbox)."""
    if img.size == (int(widthPx), int(heightPx)):
        return img.copy()
    x0 = (img.width - int(widthPx)) // 2
    y0 = (img.height - int(heightPx)) // 2
    out = place_box(img, (x0, y0, x0 + int(widthPx), y0 + int(heightPx)), fill)
    return out.convert('RGB') if img.mode == 'RGB' else out


def crop_region(img: Image.Image, region: Tuple[int, int, int, int]) -> Image.Image:
    """Crop to (x0, y0, x1, y1) (x1/y1 exclusive), clamped to the image.
    Raises when the clamped box is empty."""
    ax, ay, bx, by = (int(v) for v in region)
    x0, x1 = max(0, min(ax, bx)), min(img.width, max(ax, bx))
    y0, y1 = max(0, min(ay, by)), min(img.height, max(ay, by))
    if x1 <= x0 or y1 <= y0:
        raise ImagePostError(f'Crop region {tuple(region)} is empty inside a '
                             f'{img.width}x{img.height} image')
    return img.crop((x0, y0, x1, y1))


# ====================================================================== #
# Colour operations
# ====================================================================== #
def _border_connected(mask: np.ndarray) -> np.ndarray:
    """True where ``mask`` is set AND reachable from the image border."""
    try:
        from scipy import ndimage
        labels, _ = ndimage.label(mask)
        border = np.unique(np.concatenate(
            [labels[0], labels[-1], labels[:, 0], labels[:, -1]]))
        border = border[border != 0]
        return np.isin(labels, border)
    except ImportError:  # pure-numpy flood by repeated dilation of the seed
        seed = np.zeros_like(mask)
        seed[0, :] = seed[-1, :] = seed[:, 0] = seed[:, -1] = True
        reach = seed & mask
        while True:
            grown = reach.copy()
            grown[1:, :] |= reach[:-1, :]
            grown[:-1, :] |= reach[1:, :]
            grown[:, 1:] |= reach[:, :-1]
            grown[:, :-1] |= reach[:, 1:]
            grown &= mask
            if np.array_equal(grown, reach):
                return reach
            reach = grown


def remove_white(img: Image.Image, tol: int = 0, soft: int = 0,
                 border_connected: bool = False) -> Image.Image:
    """Make white (every channel >= 255 - tol) transparent.

    ``soft`` > 0 ramps alpha from 0 at the tolerance edge to 255 ``soft``
    levels of whiteness-distance further in, for anti-aliased edges.
    ``border_connected`` only clears white regions that touch the image
    border, so white inside the model survives."""
    arr = _rgba(img)
    dist = (255 - arr[..., :3].astype(np.int16)).max(axis=2)  # 0 = pure white
    tol = max(0, int(tol))
    mask = dist <= tol
    if border_connected:
        mask = _border_connected(mask)
    out = arr.copy()
    out[mask, 3] = 0
    if soft and int(soft) > 0:
        ramp = np.clip((dist - tol) * 255 // int(soft), 0, 255).astype(np.uint8)
        edge = ~mask & (dist > tol) & (dist <= tol + int(soft))
        if border_connected:
            near = _dilate(mask)
            edge &= near
        out[edge, 3] = np.minimum(out[edge, 3], ramp[edge])
    return _from_rgba(out)


def _dilate(mask: np.ndarray) -> np.ndarray:
    grown = mask.copy()
    grown[1:, :] |= mask[:-1, :]
    grown[:-1, :] |= mask[1:, :]
    grown[:, 1:] |= mask[:, :-1]
    grown[:, :-1] |= mask[:, 1:]
    return grown


def set_background(img: Image.Image, color: Color) -> Image.Image:
    """Composite onto an opaque ``color`` (returns RGB)."""
    base = Image.new('RGBA', img.size, parse_color(color) + (255,))
    return Image.alpha_composite(base, img.convert('RGBA')).convert('RGB')


def to_grayscale(img: Image.Image) -> Image.Image:
    """Luma (ITU-R 601) grayscale, kept as RGB(A) so downstream steps and
    writers see one mode; alpha is preserved."""
    arr = _rgba(img)
    luma = (arr[..., 0].astype(np.uint32) * 299 + arr[..., 1].astype(np.uint32) * 587
            + arr[..., 2].astype(np.uint32) * 114 + 500) // 1000
    arr[..., 0] = arr[..., 1] = arr[..., 2] = luma.astype(np.uint8)
    out = _from_rgba(arr)
    return out if img.mode in ('RGBA', 'LA') else out.convert('RGB')


def to_mono(img: Image.Image, threshold: int = 128, fg: Color = (0, 0, 0),
            bg: Color = (255, 255, 255)) -> Image.Image:
    """Two-colour image: luma < ``threshold`` becomes ``fg``, else ``bg``.
    Transparent pixels stay transparent."""
    gray = _rgba(to_grayscale(img))
    dark = gray[..., 0] < int(threshold)
    out = np.empty_like(gray)
    out[dark, :3] = parse_color(fg)
    out[~dark, :3] = parse_color(bg)
    out[..., 3] = gray[..., 3]
    res = _from_rgba(out)
    return res if img.mode in ('RGBA', 'LA') else res.convert('RGB')


def apply_colouring(img: Image.Image, mode: str) -> Image.Image:
    if mode in ('colour', 'color', '', None):
        return img
    if mode in ('grayscale', 'gray', 'grey'):
        return to_grayscale(img)
    if mode == 'mono':
        return to_mono(img)
    raise ImagePostError(f'Unknown colouring: {mode!r}')


# ====================================================================== #
# Size
# ====================================================================== #
def resize_to(img: Image.Image, widthPx: int, heightPx: int) -> Image.Image:
    if widthPx < 1 or heightPx < 1:
        raise ImagePostError('Image size must be at least 1x1 px')
    if img.size == (widthPx, heightPx):
        return img.copy()
    return img.resize((int(widthPx), int(heightPx)), Image.LANCZOS)


def fit_within(img: Image.Image, widthPx: int, heightPx: int) -> Image.Image:
    """Scale (keeping aspect) so the image fits inside the box."""
    scale = min(widthPx / img.width, heightPx / img.height)
    return resize_to(img, max(1, int(round(img.width * scale))),
                     max(1, int(round(img.height * scale))))


# ====================================================================== #
# Annotation
# ====================================================================== #
def _font(size: int):
    try:
        return ImageFont.load_default(size=size)
    except TypeError:  # Pillow < 10.1
        return ImageFont.load_default()


def add_title(img: Image.Image, text: str, color: Color = (0, 0, 0),
              background: Color = (255, 255, 255), size: int = 0) -> Image.Image:
    """Add a title band ABOVE the image (height grows by the band). The text
    is centred horizontally. Empty text returns an unchanged copy."""
    if not text:
        return img.copy()
    size = int(size) or max(12, img.height // 25)
    band = int(size * 1.8)
    base = img.convert('RGBA')
    out = Image.new('RGBA', (base.width, base.height + band),
                    parse_color(background) + (255,))
    out.paste(base, (0, band))
    draw = ImageDraw.Draw(out)
    font = _font(size)
    left, top, right, bottom = draw.textbbox((0, 0), text, font=font)
    draw.text(((base.width - (right - left)) // 2 - left,
               (band - (bottom - top)) // 2 - top), text,
              fill=parse_color(color) + (255,), font=font)
    return out.convert(img.mode if img.mode in ('RGB', 'RGBA') else 'RGBA')


def add_ruler(img: Image.Image, lengthPx: int, label: str = '',
              color: Color = (0, 0, 0), thickness: int = 0,
              margin: int = 0) -> Image.Image:
    """Draw a scale bar of exactly ``lengthPx`` x ``thickness`` px with end
    ticks at the bottom-left, ``label`` above it. Drawn in place on a copy,
    so the image size is unchanged."""
    if lengthPx < 1:
        raise ImagePostError('Ruler length must be at least 1 px')
    out = img.convert('RGBA')
    margin = int(margin) or max(6, img.width // 50)
    thick = int(thickness) or max(2, img.height // 200)
    x0 = margin
    x1 = x0 + int(lengthPx)
    if x1 > out.width - 1:
        raise ImagePostError(f'Ruler ({lengthPx}px) does not fit in a '
                             f'{out.width}px wide image')
    y1 = out.height - margin
    y0 = y1 - thick
    draw = ImageDraw.Draw(out)
    fill = parse_color(color) + (255,)
    draw.rectangle([x0, y0, x1 - 1, y1 - 1], fill=fill)
    tick = thick * 3
    draw.rectangle([x0, y1 - tick, x0 + thick - 1, y1 - 1], fill=fill)
    draw.rectangle([x1 - thick, y1 - tick, x1 - 1, y1 - 1], fill=fill)
    if label:
        font = _font(max(10, thick * 5))
        draw.text((x0, y1 - tick - thick * 6), label, fill=fill, font=font)
    return out.convert(img.mode if img.mode in ('RGB', 'RGBA') else 'RGBA')


# ====================================================================== #
# Writing
# ====================================================================== #
FORMAT_ALIASES = {'jpg': 'jpeg', 'jpeg': 'jpeg', 'png': 'png', 'bmp': 'bmp',
                  'tif': 'tiff', 'tiff': 'tiff'}
_ALPHA_FORMATS = ('png', 'tiff')


def normalise_format(fmt: str) -> str:
    key = (fmt or '').lower().lstrip('.')
    if key not in FORMAT_ALIASES:
        raise ImagePostError(f'Unsupported raster format: {fmt!r}')
    return FORMAT_ALIASES[key]


def save_raster(img: Image.Image, path, fmt: str, quality: int = 95, dpi: int = 0,
                compression: Optional[int] = None,
                flatten_color: Color = (255, 255, 255)) -> list:
    """Write ``img`` as png | jpeg | tiff | bmp. Formats without alpha
    (jpeg, bmp) are flattened onto ``flatten_color``; the returned list names
    that as a warning. ``dpi`` is stored as file metadata."""
    fmt = normalise_format(fmt)
    warnings = []
    out = img
    if fmt not in _ALPHA_FORMATS and img.mode in ('RGBA', 'LA', 'P'):
        a = np.asarray(img.convert('RGBA'))[..., 3]
        if int(a.min()) < 255:
            warnings.append(f'{fmt.upper()} has no transparency; transparent '
                            f'pixels were flattened onto the background colour')
        out = set_background(img, flatten_color)
    elif fmt in ('jpeg', 'bmp') and img.mode != 'RGB':
        out = img.convert('RGB')
    kwargs: dict = {}
    if dpi:
        kwargs['dpi'] = (int(dpi), int(dpi))
    if fmt == 'jpeg':
        kwargs['quality'] = max(1, min(100, int(quality)))
    elif fmt == 'png':
        kwargs['compress_level'] = 6 if compression is None else max(0, min(9, int(compression)))
    elif fmt == 'tiff':
        kwargs['compression'] = ('tiff_lzw' if compression is None or compression
                                 else 'raw')
    if fmt == 'tiff' and isinstance(compression, str):
        kwargs['compression'] = TIFF_COMPRESSION.get(compression.lower(), 'tiff_lzw')
    with atomic_path(path) as _tmp:
        out.save(_tmp, format=fmt.upper() if fmt != 'jpeg' else 'JPEG', **kwargs)
    return warnings


# The form's TIFF compression names -> Pillow's (SCN-15).
TIFF_COMPRESSION = {'none': 'raw', 'raw': 'raw', 'lzw': 'tiff_lzw',
                    'deflate': 'tiff_adobe_deflate', 'packbits': 'packbits'}


def ink_for(img: Image.Image, box: Tuple[int, int, int, int]) -> Tuple[int, int, int]:
    """Black or white, whichever stands out on ``box`` of ``img`` (SCN-11).
    A mostly transparent area counts as light (it is usually placed on a page)."""
    x0, y0, x1, y1 = (int(v) for v in box)
    x0, y0 = max(0, x0), max(0, y0)
    x1, y1 = min(img.width, max(x0 + 1, x1)), min(img.height, max(y0 + 1, y1))
    arr = _rgba(img.crop((x0, y0, x1, y1)))
    if arr.size == 0 or float(arr[..., 3].mean()) < 128:
        return (0, 0, 0)
    luma = (arr[..., 0] * 0.299 + arr[..., 1] * 0.587 + arr[..., 2] * 0.114).mean()
    return (255, 255, 255) if luma < 128 else (0, 0, 0)


def nice_length(value: float) -> float:
    """The largest 1, 2 or 5 x 10^k not above ``value`` (> 0)."""
    import math
    if value <= 0:
        raise ImagePostError('Length must be positive')
    exp = math.floor(math.log10(value))
    for step in (5, 2, 1):
        cand = step * 10 ** exp
        if cand <= value * (1 + 1e-9):
            return float(cand)
    return float(10 ** exp)
