#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Semantic validation of a staged scaffold (W1-E: C-03, C-04, C-05, C-08,
C-13, C-14).

``scaffoldErrors(scaffold)`` inspects a scaffold whose fields may still be the
raw text the dialog holds (numbers as ``str``, sample counts as ``str`` or
``int``) and returns one human-readable message per problem; an empty list
means the scaffold is geometrically and numerically sound.  It never mutates
the scaffold.  The XSD dry run that complements it lives in
``ScaffoldsDB.scaffoldErrors``.
"""
from __future__ import annotations

import math

from PySide6.QtCore import QCoreApplication

from foamflow.base.scaffold.disk_scaffold import DiskScaffold
from foamflow.base.scaffold.iso_clip import IsoClipScaffold
from foamflow.base.scaffold.iso_surface import IsoSurface
from foamflow.base.scaffold.line_scaffold import LineScaffold
from foamflow.base.scaffold.parallelogram import Parallelogram
from foamflow.base.scaffold.plane_scaffold import PlaneScaffold
from foamflow.base.scaffold.point_scaffold import PointScaffold
from foamflow.base.scaffold.sphere_scaffold import SphereScaffold


# Smallest sample counts that give a non-degenerate surface; they match the
# minima the dialogs already enforced (disk circumference raised to 3: one or
# two circumferential samples produce zero-area cells).
MIN_LINE_SAMPLES = 2
MIN_PARALLELOGRAM_SAMPLES = 2
MIN_SPHERE_SAMPLES = 4
MIN_DISK_RADIAL_SAMPLES = 1
MIN_DISK_CIRCUMFERENTIAL_SAMPLES = 3


class ScaffoldValidationError(ValueError):
    """Raised by ScaffoldsDB when a scaffold cannot be stored."""

    def __init__(self, messages: list[str]):
        super().__init__('\n'.join(messages))
        self.messages = list(messages)


def _tr(text: str) -> str:
    return QCoreApplication.translate('ScaffoldValidation', text)


def finiteNumber(value) -> float | None:
    """float(value) when it is a finite number, else None."""
    try:
        number = float(str(value).strip())
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def integerAtLeast(value, minimum: int) -> int | None:
    """int(value) -- the same parse the dialogs apply -- when >= minimum."""
    try:
        number = int(value) if isinstance(value, int) else int(str(value))
    except (TypeError, ValueError):
        return None
    return number if number >= minimum else None


class _Collector:
    def __init__(self):
        self.messages: list[str] = []

    def add(self, message: str):
        self.messages.append(message)

    def number(self, value, label: str) -> float | None:
        n = finiteNumber(value)
        if n is None:
            self.add(_tr('{0} must be a finite number.').format(label))
        return n

    def vector(self, s, prefix: str, label: str) -> tuple | None:
        values = [self.number(getattr(s, prefix + axis), f'{label} {axis}') for axis in 'XYZ']
        return None if any(v is None for v in values) else tuple(values)

    def samples(self, value, minimum: int, label: str) -> int | None:
        n = integerAtLeast(value, minimum)
        if n is None:
            self.add(_tr('{0} must be a whole number of at least {1}.').format(label, minimum))
        return n


def _sub(a, b):
    return tuple(x - y for x, y in zip(a, b))


def _norm(v):
    return math.sqrt(sum(x * x for x in v))


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def scaffoldErrors(s) -> list[str]:
    c = _Collector()
    message = nameRuleError(getattr(s, 'name', ''))
    if message:
        c.add(message)

    if isinstance(s, DiskScaffold):
        c.vector(s, 'center', _tr('Center'))
        normal = c.vector(s, 'normal', _tr('Normal'))
        if normal is not None and _norm(normal) == 0.0:
            c.add(_tr('Normal must not be the zero vector.'))
        outer = c.number(s.outerRadius, _tr('Outer radius'))
        inner = c.number(s.innerRadius, _tr('Inner radius'))
        if outer is not None and outer <= 0:
            c.add(_tr('Outer radius should be greater than zero.'))
        if inner is not None and inner < 0:
            c.add(_tr('Inner radius should not be negative.'))
        if outer is not None and inner is not None and 0 <= inner and 0 < outer <= inner:
            c.add(_tr('Inner radius must be smaller than the outer radius.'))
        c.samples(s.radialSamples, MIN_DISK_RADIAL_SAMPLES, _tr('Radial number of samples'))
        c.samples(s.circumferentialSamples, MIN_DISK_CIRCUMFERENTIAL_SAMPLES,
                  _tr('Circumferential number of samples'))

    elif isinstance(s, SphereScaffold):
        c.vector(s, 'center', _tr('Center'))
        radius = c.number(s.radius, _tr('Radius'))
        if radius is not None and radius <= 0:
            c.add(_tr('Radius should be greater than zero.'))
        c.samples(s.longitudeSamples, MIN_SPHERE_SAMPLES, _tr('Longitude number of samples'))
        c.samples(s.latitudeSamples, MIN_SPHERE_SAMPLES, _tr('Latitude number of samples'))

    elif isinstance(s, Parallelogram):
        origin = c.vector(s, 'origin', _tr('Origin'))
        p1 = c.vector(s, 'point1', _tr('Point 1'))
        p2 = c.vector(s, 'point2', _tr('Point 2'))
        if origin is not None and p1 is not None and p2 is not None:
            e1, e2 = _sub(p1, origin), _sub(p2, origin)
            n1, n2 = _norm(e1), _norm(e2)
            if n1 == 0.0 or n2 == 0.0 or _norm(_cross(e1, e2)) <= 1e-12 * n1 * n2:
                c.add(_tr('Origin, Point 1 and Point 2 must not be collinear or coincident.'))
        c.samples(s.point1Samples, MIN_PARALLELOGRAM_SAMPLES, _tr('Point 1 number of samples'))
        c.samples(s.point2Samples, MIN_PARALLELOGRAM_SAMPLES, _tr('Point 2 number of samples'))

    elif isinstance(s, LineScaffold):  # RakeScaffold included
        p1 = c.vector(s, 'point1', _tr('Point 1'))
        p2 = c.vector(s, 'point2', _tr('Point 2'))
        if p1 is not None and p2 is not None and _norm(_sub(p2, p1)) == 0.0:
            c.add(_tr('Point 1 and Point 2 must be different.'))
        c.samples(s.numberOfSamples, MIN_LINE_SAMPLES, _tr('Number of samples'))

    elif isinstance(s, PlaneScaffold):
        c.vector(s, 'origin', _tr('Origin'))
        normal = c.vector(s, 'normal', _tr('Normal'))
        if normal is not None and _norm(normal) == 0.0:
            c.add(_tr('Normal must not be the zero vector.'))
        if s.bounded:
            lo = c.vector(s, 'boundsMin', _tr('Bounds min'))
            hi = c.vector(s, 'boundsMax', _tr('Bounds max'))
            if lo is not None and hi is not None and any(a >= b for a, b in zip(lo, hi)):
                c.add(_tr('Each bounds max must be greater than the bounds min.'))

    elif isinstance(s, PointScaffold):
        c.vector(s, 'point', _tr('Point'))

    elif isinstance(s, IsoSurface):
        tokens = str(s.isoValues or '').split()
        if not tokens:
            c.add(_tr('No value for Iso-Values'))
        elif any(finiteNumber(t) is None for t in tokens):
            c.add(_tr('Iso-Values must be finite numbers.'))
        if c.samples(s.surfacePerValue, 1, _tr('Surfaces per value')) is not None:
            spacing = c.number(s.spacing, _tr('Spacing'))
            if spacing is not None and spacing <= 0:
                c.add(_tr('Spacing value should be greater than zero'))

    elif isinstance(s, IsoClipScaffold):
        lo = c.number(s.minValue, _tr('Min value'))
        hi = c.number(s.maxValue, _tr('Max value'))
        if lo is not None and hi is not None and hi <= lo:
            c.add(_tr('Max must be greater than Min.'))

    elif hasattr(s, 'validationErrors'):  # Regions and Curves (WP-40)
        for message in s.validationErrors():
            c.add(message)

    return c.messages


# --------------------------------------------------------------------------- #
# Results object name rule (user decision D-8, 2026-10-24).
#
# One rule for every path that names a scaffold: the Classic dialogs'
# validator ``^[A-Za-z_][A-Za-z0-9_-]*`` (no '.').  The inline Surface editor
# (SurfaceEditor.nameError), the SCF API (create / set / rename / duplicate,
# through ScaffoldsDB.scaffoldErrors) and the Classic dialogs' OK all call
# :func:`nameRuleError`.  A dotted name written by an older project still
# loads and displays (ScaffoldsDB.load does not validate); the next edit or
# save is refused with :data:`NAME_RULE_MESSAGE` -- never a silent rename.
# --------------------------------------------------------------------------- #
NAME_PATTERN = r'^[A-Za-z_][A-Za-z0-9_-]*$'
_NAME_RULE_RE = None


NAME_RULE_MESSAGE = ('The name must start with a letter or "_" and use only letters, digits, "_" and "-" '
                     '(no ".", spaces or other characters).')


def nameRuleMessage() -> str:
    return _tr(NAME_RULE_MESSAGE)


def nameRuleError(name) -> str | None:
    """Why ``name`` breaks the Results object name rule (D-8), or None.  Empty -> 'Enter the name.'"""
    global _NAME_RULE_RE
    import re
    text = str(name or '')
    if not text.strip():
        return _tr('Enter the name.')
    if _NAME_RULE_RE is None:
        _NAME_RULE_RE = re.compile(NAME_PATTERN)
    if not _NAME_RULE_RE.match(text):
        return nameRuleMessage()
    return None
