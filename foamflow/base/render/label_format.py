# -*- coding: utf-8 -*-
"""Validation of the colour-bar number format before it reaches VTK.

vtkScalarBarActor hands the string to snprintf() together with one double.  A
format with any other conversion (``%s``, ``%n``, ``%d%%%s``, ``%*d`` ...) makes
snprintf read arguments that were never passed, which is a native crash.  Only a
format with exactly one floating-point conversion (``%g %e %f`` and flags / width
/ precision) is accepted; anything else is replaced by the default and a message
is shown (status bar + log).
"""
from __future__ import annotations

import logging
import math
import re

logger = logging.getLogger(__name__)

DEFAULT_FORMAT = '%-#6.5g'
_MAX_LEN = 64
# literal text, '%%', or one conversion: flags, width <= 3 digits, precision <= 3 digits
_CONVERSION = re.compile(r'%[-+ #0]{0,5}\d{0,3}(?:\.\d{1,3})?[eEfFgG]')
_TOKEN = re.compile(r'%%|%|[^%]+')
_reported: set = set()


def validationError(fmt) -> str | None:
    """None when ``fmt`` is safe for VTK, else a short explanation."""
    if not isinstance(fmt, str) or not fmt.strip():
        return 'The label format is empty.'
    if len(fmt) > _MAX_LEN:
        return f'The label format is longer than {_MAX_LEN} characters.'
    if '\x00' in fmt:
        return 'The label format contains a NUL character.'
    pos = 0
    conversions = 0
    while pos < len(fmt):
        if fmt.startswith('%%', pos):
            pos += 2
        elif fmt[pos] == '%':
            m = _CONVERSION.match(fmt, pos)
            if m is None:
                return ('Only one numeric conversion such as %g, %e or %f '
                        '(optional flags, width, precision) is allowed.')
            conversions += 1
            pos = m.end()
        else:
            pos += 1
    if conversions != 1:
        return ('The label format must contain exactly one numeric conversion '
                'such as %g, %e or %f.')
    return None


def _notify(text: str) -> None:
    logger.warning('colour bar: %s', text)
    try:
        from foamflow.app import app
        window = getattr(app, 'window', None)
        bar = window.statusBar() if window is not None else None
        if bar is not None:
            bar.showMessage(text, 15000)
    except Exception as exc:       # no GUI (tests, headless): the log line is enough
        logger.debug('no status bar (headless): %s', exc)


def safe(fmt, default: str = DEFAULT_FORMAT) -> str:
    """``fmt`` when VTK can take it, else ``default`` (reported once per value)."""
    error = validationError(fmt)
    if error is None:
        return fmt
    if fmt not in _reported:
        _reported.add(fmt)
        _notify(f'Legend label format {fmt!r} was rejected ({error}) - using {default}.')
    return default


# G-10: on a small range the fixed precision prints every tick the same
# (five ticks of 1.0132e+05).  Precision is raised, flags and width kept,
# until neighbouring ticks differ.
_MAX_PRECISION = 15
_PRECISION = re.compile(r'(%[-+ #0]{0,5}\d{0,3})(?:\.(\d{1,3}))?([eEfFgG])')


def _conversion(fmt: str):
    """The match of the one numeric conversion (a literal '%%' is skipped)."""
    pos = 0
    while pos < len(fmt):
        if fmt.startswith('%%', pos):
            pos += 2
        elif fmt[pos] == '%':
            return _PRECISION.match(fmt, pos)
        else:
            pos += 1
    return None


def tickValues(lo: float, hi: float, labels: int) -> list:
    """The values vtkScalarBarActor labels: ``labels`` evenly spaced in [lo, hi]."""
    n = max(2, int(labels))
    return [lo + (hi - lo) * i / (n - 1) for i in range(n)]


def adaptive(fmt: str, lo, hi, labels: int = 5) -> str:
    """``fmt`` with just enough precision that the ``labels`` ticks of
    ``[lo, hi]`` print differently.  ``fmt`` must already be ``safe``; a range
    that is degenerate (lo == hi) or not finite keeps ``fmt``."""
    try:
        lo, hi = float(lo), float(hi)
    except (TypeError, ValueError):
        return fmt
    if not (math.isfinite(lo) and math.isfinite(hi)) or lo == hi:
        return fmt
    m = _conversion(fmt)
    if m is None:
        return fmt
    ticks = tickValues(lo, hi, labels)

    def distinct(f):
        try:
            texts = [f % v for v in ticks]
        except (TypeError, ValueError):
            return True
        return all(a != b for a, b in zip(texts, texts[1:]))

    def accurate(f):
        # each label within 5 % of a tick step of its value (not just distinct)
        tolerance = 0.05 * abs(hi - lo) / (len(ticks) - 1)
        conversion = _conversion(f).group(0)      # the number alone
        try:
            return all(abs(float((conversion % v).strip()) - v) <= tolerance
                       for v in ticks)
        except (TypeError, ValueError):
            return True

    if distinct(fmt):
        return fmt
    start = int(m.group(2)) if m.group(2) is not None else 6
    for precision in range(start + 1, _MAX_PRECISION + 1):
        candidate = (fmt[:m.start()] + f'{m.group(1)}.{precision}{m.group(3)}'
                     + fmt[m.end():])
        if distinct(candidate) and accurate(candidate):
            return candidate if validationError(candidate) is None else fmt
    return fmt
