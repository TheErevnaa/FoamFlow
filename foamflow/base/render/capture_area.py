# -*- coding: utf-8 -*-
"""The part of the 3D view a film or a list picture shows (RG-164).

The panels lie over the view, and the model is centred in what they leave free. A film of the whole view would show
the model off centre, with an empty strip where a panel was. The view registers where its free part is; this module
knows no view code.
"""
_provider = [None]
SMALLEST = 0.2          # a free part narrower than this is no picture: the whole view is used


def setProvider(provider) -> None:
    """``provider()`` gives (left, bottom, right, top) as parts of the view, y up, and the view's width / height;
    or None when nothing lies over the view."""
    _provider[0] = provider


def shownPart(size, aspect=None):
    """(left, top, right, bottom) as parts of a window of ``size`` pixels, y down; None for the whole window.

    ``aspect``: the shape of a film with a chosen size. The free part is then widened or heightened to that shape as
    far as the window goes, so nothing of the model is cut."""
    try:
        area = _provider[0]() if _provider[0] is not None else None
        width, height = (float(v) for v in size)
    except Exception:  # noqa: BLE001 - a film is still made when the panels cannot be asked
        return None
    if not area or width <= 0 or height <= 0:
        return None
    left, bottom, right, top, shape = area
    if abs(shape * height / width - 1.0) > 0.03 or right - left < SMALLEST or top - bottom < SMALLEST:
        return None                 # another window than the one the panels lie on
    x0, x1, y0, y1 = left, right, 1.0 - top, 1.0 - bottom
    if aspect:
        have = (x1 - x0) * width / ((y1 - y0) * height)
        if have < aspect:
            x0, x1 = _grown(x0, x1, (y1 - y0) * height * aspect / width)
        else:
            y0, y1 = _grown(y0, y1, (x1 - x0) * width / aspect / height)
    return (x0, y0, x1, y1) if (x1 - x0) * (y1 - y0) < 0.999 else None


def _grown(low, high, length) -> tuple:
    """``length`` around the middle of low..high, moved to stay inside 0..1."""
    if length >= 1.0:
        return 0.0, 1.0
    low = min(max(0.0, (low + high - length) / 2.0), 1.0 - length)
    return low, low + length


def cut(frame, part):
    """The rows and columns of ``frame`` (top row first) that ``part`` covers."""
    if part is None:
        return frame
    height, width = frame.shape[:2]
    x0, y0, x1, y1 = (round(p * n) for p, n in zip(part, (width, height, width, height)))
    return frame[y0:y1, x0:x1]


def cutImage(image, size):
    """The free part of a captured ``vtkImageData`` of a window of ``size`` pixels; the image itself when it is all."""
    part = shownPart(size)
    if part is None:
        return image
    from vtkmodules.vtkImagingCore import vtkExtractVOI, vtkImageTranslateExtent
    width, height = image.GetDimensions()[:2]
    x0, y0, x1, y1 = (round(p * n) for p, n in zip(part, (width, height, width, height)))
    voi = vtkExtractVOI()
    voi.SetInputData(image)
    voi.SetVOI(x0, x1 - 1, height - y1, height - y0 - 1, 0, 0)         # an image starts at its bottom row
    moved = vtkImageTranslateExtent()
    moved.SetInputConnection(voi.GetOutputPort())
    moved.SetTranslation(-x0, y1 - height, 0)
    moved.Update()
    return moved.GetOutput()


def shownSize(size) -> tuple:
    """The pixels of a film "as on screen" of a window of ``size``."""
    part = shownPart(size)
    if part is None:
        return tuple(size)
    return tuple(round(part[i + 2] * n) - round(part[i] * n) for i, n in enumerate(size))
