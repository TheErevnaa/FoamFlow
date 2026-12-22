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
import weakref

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


# --------------------------------------------------------------------------- #
# one number rule for every legend (owner, 2026-12-21: RG-152 to RG-155)
#
# Automatic writes all numbers of a legend alike: one notation, one number of
# decimals, no bare dot and no needless zeros. Every style, also Decimal,
# Scientific and a custom code, gets as many digits as it takes for each printed
# number to lie within 5 % of the gap to its neighbour; flags, width and the text
# around a custom code stay.
# --------------------------------------------------------------------------- #
_MAX_PRECISION = 15
_PRECISION = re.compile(r'(%[-+ #0]{0,5}\d{0,3})(?:\.(\d{1,3}))?([eEfFgG])')
_AUTOMATIC = re.compile(r'%-#6\.(\d{1,2})g')     # what the Automatic style stores
_TOLERANCE = 0.05       # of the gap between two numbers
_ROUND_OFF = 1e-6       # of the span: an end this near to 0 is 0
_PLAIN = (-3, 5)        # powers of ten of the largest number written without an exponent
_WIDE = 1e3             # hi / lo from which a log legend is written with exponents


def automaticCode(digits: int) -> str:
    """The code the Automatic style stores for ``digits`` digits."""
    return f'%-#6.{max(1, int(digits))}g'


def automaticDigits(fmt) -> int | None:
    """The digits of a code the Automatic style stored; None for every other code (Decimal, Scientific, custom)."""
    m = _AUTOMATIC.fullmatch((fmt or '').strip())
    return max(1, int(m.group(1))) if m is not None else None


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


def tickValues(lo: float, hi: float, labels: int, log: bool = False) -> list:
    """The values vtkScalarBarActor labels: ``labels`` of them, evenly spaced in [lo, hi] (in powers on a log
    legend)."""
    n = max(2, int(labels))
    if log and lo > 0 and hi > 0:
        a, b = math.log10(lo), math.log10(hi)
        return [10 ** (a + i / (n - 1) * (b - a)) for i in range(n)]
    return [lo + i / (n - 1) * (hi - lo) for i in range(n)]


def _raised(write, precision: int, values: list) -> int:
    """The first precision from ``precision`` on at which every number ``write(precision)`` prints is right."""
    values = sorted(set(values))
    gaps = [b - a for a, b in zip(values, values[1:])]
    if not gaps:
        return precision
    near = [min(gaps[max(0, i - 1):i + 1]) for i in range(len(values))]
    for p in range(precision, _MAX_PRECISION + 1):
        code = write(p)
        if all(abs(float(code % v) - v) <= _TOLERANCE * gap for v, gap in zip(values, near)):
            return p
    return max(precision, _MAX_PRECISION)


def _automatic(values: list, digits: int, log: bool) -> str:
    top = max(abs(v) for v in values)
    if not top:
        return '%.0f'
    power = math.floor(math.log10(top) + 1e-12)
    low = min(values)
    wide = log and low > 0 and max(values) / low >= _WIDE
    letter = 'f' if not wide and _PLAIN[0] <= power <= _PLAIN[1] else 'e'
    decimals = 1 if wide else digits - 1 if letter == 'e' else max(0, digits - 1 - power)
    decimals = _raised(lambda p: f'%.{p}{letter}', decimals, values)
    while decimals and all((f'%.{decimals}{letter}' % v).split('e')[0].endswith('0') for v in values):
        decimals -= 1
    return f'%.{decimals}{letter}'


def forValues(fmt: str, values, log: bool = False) -> str:
    """The code that writes ``values``, the numbers of one legend, in the style ``fmt``."""
    values = [float(v) for v in values]
    digits = automaticDigits(fmt)
    if not values or not all(math.isfinite(v) for v in values):
        return fmt if digits is None else f'%.{digits}g'
    if digits is not None:
        return _automatic(values, digits, log)
    m = _conversion(fmt)
    if m is None:
        return fmt
    start = int(m.group(2)) if m.group(2) is not None else 6
    precision = _raised(lambda p: f'{m.group(1)}.{p}{m.group(3)}', start, values)
    if precision == start:
        return fmt
    raised = f'{fmt[:m.start()]}{m.group(1)}.{precision}{m.group(3)}{fmt[m.end():]}'
    return raised if validationError(raised) is None else fmt


def adaptive(fmt: str, lo, hi, labels: int = 5, log: bool = False) -> str:
    """The code for a legend of ``labels`` numbers over [lo, hi]. ``fmt`` must already be ``safe``."""
    try:
        lo, hi = withoutRoundOff(float(lo), float(hi))
    except (TypeError, ValueError):
        return forValues(fmt, ())
    if not (math.isfinite(lo) and math.isfinite(hi)):
        return forValues(fmt, ())
    return forValues(fmt, [lo] if lo == hi else tickValues(lo, hi, labels, log), log)


def withoutRoundOff(lo: float, hi: float) -> tuple:
    """An end that is zero but for solver round-off is written 0 (-1.9656e-09 on a 0 to 1 scale)."""
    small = abs(hi - lo) * _ROUND_OFF
    return 0.0 if abs(lo) < small else lo, 0.0 if abs(hi) < small else hi


def _writesMinusZero(fmt: str, value: float) -> bool:
    m = _conversion(fmt)
    return value < 0 and m is not None and float(m.group(0) % value) == 0


def writtenRange(fmt: str, lo: float, hi: float, labels: int = 5, log: bool = False) -> tuple:
    """The ends to write for [lo, hi] with ``fmt``, so that no number reads "-0.00"."""
    lo, hi = withoutRoundOff(lo, hi)
    if not log and math.isfinite(lo) and math.isfinite(hi):
        for value in tickValues(lo, hi, labels):
            if _writesMinusZero(fmt, value):
                step = abs(hi - lo) * 1e-12 - value
                return lo + step, hi + step
    return lo, hi


def texts(fmt: str, lo, hi, labels: int = 5, log: bool = False) -> list:
    """The numbers of a legend as they are written."""
    code = adaptive(fmt, lo, hi, labels, log)
    return [(code % v).strip() for v in tickValues(*writtenRange(code, float(lo), float(hi), labels, log), labels, log)]


class _Numbers:
    """What ``dress`` keeps on a legend: the chosen format, the colour table and its copy with the written ends."""
    fmt = DEFAULT_FORMAT
    source = tag = table = None


def dress(bar, fmt=None) -> None:
    """Write the numbers of ``bar`` (a vtkScalarBarActor) by the rule, in the style ``fmt`` (None: the style it was
    given before). The range, the log scale, the number of labels and the typed ticks are read from the bar; a later
    change of its colour table is followed. Call it again after a change of the number of labels or the ticks."""
    numbers = getattr(bar, '_numbers', None)
    if not isinstance(numbers, _Numbers):
        if fmt is None:
            return
        numbers = bar._numbers = _Numbers()
    if fmt is not None:
        numbers.fmt = safe(fmt)
    lut = bar.GetLookupTable()
    if lut is None:
        return
    if lut is not numbers.source and lut is not numbers.table:
        if numbers.source is not None:
            numbers.source.RemoveObserver(numbers.tag)
        known = weakref.ref(bar)

        def follow(*_args):
            if known() is not None:
                _write(known(), numbers)
        numbers.source, numbers.tag = lut, lut.AddObserver('ModifiedEvent', follow)
    _write(bar, numbers)


def _write(bar, numbers) -> None:
    source = numbers.source
    lo, hi = source.GetRange()[:2]
    count, log = max(2, bar.GetNumberOfLabels()), bool(source.UsingLogScale())
    array = bar.GetCustomLabels() if bar.GetUseCustomLabels() else None
    typed = [array.GetValue(i) for i in range(array.GetNumberOfTuples())] if array is not None else []
    if typed:
        small = abs(hi - lo) * _ROUND_OFF
        typed = [0.0 if abs(v) < small else v for v in typed]
        code = forValues(numbers.fmt, typed, log)
        written = withoutRoundOff(lo, hi)
        for i, value in enumerate(typed):
            array.SetValue(i, 0.0 if _writesMinusZero(code, value) else value)
    else:
        code = adaptive(numbers.fmt, lo, hi, count, log)
        written = writtenRange(code, lo, hi, count, log)
    if written == (lo, hi) or lo != lo or hi != hi:
        bar.SetLookupTable(source)
    else:                       # the same colours; only the written ends differ
        if numbers.table is None:
            numbers.table = source.NewInstance()
        copyWithRange(source, numbers.table, *written)
        bar.SetLookupTable(numbers.table)
    if bar.GetLabelFormat() != code:
        bar.SetLabelFormat(code)


def copyWithRange(source, target, lo, hi) -> None:
    """``target`` = ``source`` with the range [lo, hi] and the same colours."""
    target.DeepCopy(source)
    target.SetTableRange(lo, hi)
    for i in range(source.GetNumberOfTableValues()):
        target.SetTableValue(i, *source.GetTableValue(i))   # set after the range, so Build() keeps them
