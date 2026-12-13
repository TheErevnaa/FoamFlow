"""Units and field-header dimensions for the results API (§1.2).

S-COPY of ``view/results/reports/quantity_compute.parseDimensions`` / ``unitText``
(that module lives under ``view/`` and may not be imported here, G-API-1a).
``tests/test_w4_api_context.py`` pins parity with the view functions over
every input partition; once REP moves quantity_compute to services (S-MOVE)
this copy is replaced by an import of the moved functions.
"""
from __future__ import annotations

import gzip
import re
from pathlib import Path
from typing import Optional

_DIM_RE = re.compile(r'^\s*dimensions\s*\[([^\]]*)\]', re.MULTILINE)
_CLASS_RE = re.compile(r'^\s*class\s+([A-Za-z0-9_:<>]+)\s*;', re.MULTILINE)
_FORMAT_RE = re.compile(r'^\s*format\s+([A-Za-z]+)\s*;', re.MULTILINE)
_NAMED_UNITS = {
    (1, -1, -2, 0, 0, 0, 0): 'Pa', (1, 1, -2, 0, 0, 0, 0): 'N', (1, 2, -2, 0, 0, 0, 0): 'N·m',
    (1, 2, -3, 0, 0, 0, 0): 'W', (1, 0, -3, 0, 0, 0, 0): 'W/m²', (0, 0, 0, 0, 0, 0, 0): '-',
    (1, 0, -3, -1, 0, 0, 0): 'W/(m²·K)',     # GH UA: heat transfer coefficient
}
_BASE = ('kg', 'm', 's', 'K', 'mol', 'A', 'cd')
_SUP = str.maketrans('-0123456789', '⁻⁰¹²³⁴⁵⁶⁷⁸⁹')

HEADER_READ_BYTES = 4096


def header_dimensions(text: str):
    """The 7 exponents of a ``dimensions [...]`` entry, or None."""
    m = _DIM_RE.search(text or '')
    if not m:
        return None
    try:
        vals = [float(v) for v in m.group(1).split()]
    except ValueError:
        return None
    if len(vals) == 5:
        vals += [0.0, 0.0]
    if len(vals) != 7:
        return None
    return tuple(int(v) if float(v).is_integer() else v for v in vals)


def unit_text(dims) -> str:
    """'m/s', 'Pa', 'm²/s²' ... for an exponent tuple; '' for None."""
    if dims is None:
        return ''
    dims = tuple(dims)
    if dims in _NAMED_UNITS:
        return _NAMED_UNITS[dims]
    num, den = [], []
    for name, e in zip(_BASE, dims):
        if e == 0:
            continue
        p = abs(e)
        part = name if p == 1 else name + str(p).translate(_SUP)
        (num if e > 0 else den).append(part)
    top = '·'.join(num) or '1'
    if not den:
        return top
    return f'{top}/{den[0]}' if len(den) == 1 else f'{top}/({"·".join(den)})'


#: fields whose values are degrees Celsius although their header says kelvin:
#: v13 `subtract` keeps T's dimensions (T - 273.15 K), so the header cannot tell
CELSIUS_FIELDS = ('TCelsius',)


def is_celsius_field(name: str) -> bool:
    """True for ``TCelsius`` and its per-phase ``TCelsius.<phase>``."""
    return str(name or '').split('.', 1)[0] in CELSIUS_FIELDS


def field_unit_text(name: str, dims) -> str:
    """``unit_text(dims)``, except a Celsius field (header in K) is '°C'."""
    if dims is not None and is_celsius_field(name) and tuple(dims) == (0, 0, 0, 1, 0, 0, 0):
        return '°C'
    return unit_text(dims)


def field_file(directory: Path, name: str) -> Optional[Path]:
    """``<directory>/<name>`` or its ``.gz``; None when neither is a file."""
    for candidate in (Path(directory) / name, Path(directory) / (name + '.gz')):
        if candidate.is_file():
            return candidate
    return None


def read_field_header(path: Path) -> dict:
    """``{'class', 'format', 'dimensions'}`` from the first bytes of a field file.

    Bounded read (never the whole field); binary bodies are not decoded.
    Missing entries are None.
    """
    path = Path(path)
    if path.suffix == '.gz':
        with gzip.open(path, 'rb') as handle:
            raw = handle.read(HEADER_READ_BYTES)
    else:
        with path.open('rb') as handle:
            raw = handle.read(HEADER_READ_BYTES)
    text = raw.decode('utf-8', errors='replace')
    cls = _CLASS_RE.search(text)
    fmt = _FORMAT_RE.search(text)
    return {'class': cls.group(1) if cls else None,
            'format': fmt.group(1).lower() if fmt else None,
            'dimensions': header_dimensions(text)}


_CLASS_KIND = (('Scalar', 'scalar'), ('Vector', 'vector'), ('SymmTensor', 'symmTensor'),
               ('SphericalTensor', 'sphericalTensor'), ('Tensor', 'tensor'))


def class_ftype(cls: Optional[str]) -> Optional[str]:
    """'scalar' / 'vector' / ... from an OpenFOAM field class name."""
    if not cls:
        return None
    for token, kind in _CLASS_KIND:
        if token in cls:
            return kind
    return None
