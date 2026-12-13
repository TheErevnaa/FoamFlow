"""OpenFOAM v13 saturation models: the types, their coefficients, and the dict
entries the writers emit.

Source (v13, ``src/thermophysicalModels/saturationModels``):

* ``saturationTemperatureModel`` (Tsat(p)) -- read by
  heatTransferLimitedPhaseChange, phaseSurfaceBoiling and the linearTsub
  diameter model:
    - ``constant``   constantTemperature.C, entry ``value`` [K]
    - ``Antoine``    Antoine.C:63-69, ``A`` [-], ``B`` [K], ``C`` [K];
                     Tsat = B/(ln(p/1 Pa) - A) - C
    - ``polynomial`` polynomialTemperature.C:42, ``C<8>`` read as a
                     ``Polynomial<8>`` (a VectorSpace: exactly 8 numbers);
                     Tsat = sum_i C_i p^i, p in Pa
    - ``function1``  function1Temperature (a Function1 table; written by the
                     wall-boiling stack, not built here)
* ``saturationPressureModel`` (pSat(T)) -- read as ``pSat`` by the saturated
  interface composition, homogeneousCondensation and compressible cavitation:
    - ``constant``        constantPressure.C:63, entry ``value`` [Pa]
    - ``Antoine``         pSat = exp(A + B/(C + T)) Pa
    - ``ArdenBuck``       no coefficients
  ``AntoineExtended`` (AntoineExtended.C:55-67, ``A B C D F E``; pSat =
  exp(A + B/(C + T) + D ln T + E T^F) Pa) has source but is NOT compiled:
  saturationModels/Make/files comments it out (``#AntoineExtended/...``), and
  a v13 run stops with "Unknown saturationPressureModel" (bubbleColumnEvaporating
  probe, 2026-11-07). So it is refused for ``pSat`` and only reaches a case
  through the material path below, which converts it.

saturationTemperatureModelNew.C / saturationPressureModelNew.C select by
``type`` inside a sub-dict named for the entry, or read a bare number as the
constant model.

The material ``saturationPressure`` is different: it feeds the liquid's
``pv``, a Function1 of T (liquid.C:43-58, read only when ``pv`` is a
sub-dict). v13 has no Antoine Function1, so ``liquid_pv_function1`` writes an
Antoine / AntoineExtended material as the NSRDS1 Function1 (exact when C = 0,
NSRDS1.H:119 exp(a + b/T + c ln T + d T^e)) or otherwise as a table sampled
from the triple to the critical temperature at no more than 1 K spacing.

This module imports nothing from Qt or CoreDB: it is shared by the writers,
the CoreDB readers and the dialogs.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field


class SaturationModelError(ValueError):
    """A saturation model that v13 would not accept, said in words."""


TEMPERATURE_MODELS = ('constant', 'Antoine', 'polynomial')
PRESSURE_MODELS = ('constant', 'Antoine', 'ArdenBuck')

#: Has v13 source but is not in libsaturationModels (Make/files).
NOT_COMPILED = ('AntoineExtended',)

#: v13 coefficient keywords per model, in the order the dialogs show them.
COEFFICIENTS = {
    'constant': ('value',),
    'Antoine': ('A', 'B', 'C'),
    'AntoineExtended': ('A', 'B', 'C', 'D', 'E', 'F'),
    'ArdenBuck': (),
    'polynomial': ('C<8>',),
}

POLYNOMIAL_KEYWORD = 'C<8>'
POLYNOMIAL_SIZE = 8

#: (label, value) pairs for a saturation-temperature combo box.
TEMPERATURE_CHOICES = (
    ('Constant', 'constant'),
    ('Antoine', 'Antoine'),
    ('Polynomial', 'polynomial'),
)

#: Units shown beside each coefficient.
UNITS = {'value': '', 'A': '-', 'B': 'K', 'C': 'K', 'D': '-', 'E': 'K^-F', 'F': '-'}


def _number(text, name: str, model: str) -> float:
    if text is None or str(text).strip() == '':
        raise SaturationModelError(
            f'The {model} saturation model needs {name}; it has no default in OpenFOAM v13.')
    try:
        value = float(str(text).strip())
    except ValueError:
        raise SaturationModelError(
            f'{model} saturation coefficient {name} must be a number, not {text!r}.') from None
    if not math.isfinite(value):
        raise SaturationModelError(f'{model} saturation coefficient {name} must be finite.')
    return value


def parse_coefficients(text) -> list[float]:
    """Numbers from ``'1 2 3'``, ``'(1, 2, 3)'`` or a list."""
    if text is None:
        return []
    if isinstance(text, (list, tuple)):
        items = list(text)
    else:
        items = [t for t in re.split(r'[\s,;()]+', str(text)) if t]
    return [_number(t, 'a polynomial coefficient', 'polynomial') for t in items]


def polynomial_coefficients(text) -> str:
    """The v13 ``C<8>`` value: exactly eight numbers, zero padded.

    Polynomial<8>(Istream) reads a fixed VectorSpace, so a shorter list is a
    read error in v13 and a longer one cannot be represented."""
    values = parse_coefficients(text)
    if not values:
        raise SaturationModelError(
            'The polynomial saturation model needs its coefficients C0 .. C7 '
            '(Tsat = sum C_i p^i, p in Pa).')
    if len(values) > POLYNOMIAL_SIZE:
        raise SaturationModelError(
            f'The polynomial saturation model takes at most {POLYNOMIAL_SIZE} '
            f'coefficients (v13 Polynomial<8>); {len(values)} were given.')
    values += [0.0] * (POLYNOMIAL_SIZE - len(values))
    return '(' + ' '.join(_fmt(v) for v in values) + ')'


def _fmt(value: float) -> str:
    return repr(float(value)) if value != int(value) or abs(value) >= 1e16 else str(int(value))


def _antoine_entries(model: str, coeffs: dict) -> dict:
    out = {}
    for name in COEFFICIENTS[model]:
        out[name] = _number(coeffs.get(name), name, model)
    return out


def saturation_temperature_dict(model: str, *, value=None, coeffs: dict | None = None) -> dict:
    """The sub-dict of a v13 ``saturationTemperature`` entry.

    ``coeffs`` holds ``A``/``B``/``C`` for Antoine and ``coefficients`` (text
    or list, at most 8 numbers) for polynomial."""
    coeffs = coeffs or {}
    model = (model or 'constant').strip()
    if model == 'constant':
        return {'type': 'constant', 'value': value}
    if model == 'Antoine':
        return {'type': 'Antoine', **_antoine_entries('Antoine', coeffs)}
    if model == 'polynomial':
        return {'type': 'polynomial',
                POLYNOMIAL_KEYWORD: polynomial_coefficients(coeffs.get('coefficients'))}
    if model == FUNCTION1_TEMPERATURE:
        return function1_temperature_dict(coeffs.get('values'))
    raise SaturationModelError(
        f'{model!r} is not a v13 saturation temperature model offered here '
        f'(choose one of {", ".join(TEMPERATURE_MODELS)}).')


def saturation_pressure_entry(spec):
    """The v13 ``pSat`` entry from a stored spec.

    A word (``ArdenBuck``) or number is passed through as v13 reads it bare;
    a dict ``{type: ..., A: ...}`` becomes the checked sub-dict."""
    if not isinstance(spec, dict):
        return spec
    model = str(spec.get('type', '')).strip()
    if model == 'constant':
        return {'type': 'constant', 'value': _number(spec.get('value'), 'value', 'constant')}
    if model == 'Antoine':
        return {'type': model, **_antoine_entries(model, spec)}
    if model in NOT_COMPILED:
        raise SaturationModelError(
            f'{model} is not compiled into OpenFOAM v13 (saturationModels/Make/files '
            f'comments it out), so v13 stops with "Unknown saturationPressureModel". '
            f'Use Antoine or ArdenBuck.')
    if model == 'ArdenBuck':
        return {'type': 'ArdenBuck'}
    raise SaturationModelError(
        f'{model!r} is not a v13 saturation pressure model '
        f'(choose one of {", ".join(PRESSURE_MODELS)}).')


# --- evaluation (tests, the table conversion) ---------------------------------

def antoine_pressure(A, B, C, T):
    return math.exp(A + B / (C + T))


def antoine_extended_pressure(A, B, C, D, E, F, T):
    return math.exp(A + B / (C + T) + D * math.log(T) + E * T ** F)


def antoine_temperature(A, B, C, p):
    return B / (math.log(p) - A) - C


def polynomial_temperature(coefficients, p):
    return sum(c * p ** i for i, c in enumerate(parse_coefficients(coefficients)))


# --- the material saturationPressure (liquid pv Function1) -------------------

MATERIAL_PRESSURE_MODELS = ('Antoine', 'AntoineExtended')


@dataclass
class MaterialSaturationCoefficients:
    """The optional ``<saturationModel>`` child of a material saturationPressure."""
    values: dict = field(default_factory=dict)

    @staticmethod
    def fromElement(element, nsmap):
        values = {}
        if element is not None:
            node = element.find('saturationModel', namespaces=nsmap)
            if node is not None:
                for name in COEFFICIENTS['AntoineExtended']:
                    child = node.find(name, namespaces=nsmap)
                    if child is not None and child.text is not None:
                        values[name] = child.text.strip()
        return MaterialSaturationCoefficients(values)


def liquid_pv_function1(model: str, coeffs: dict, Tt, Tc):
    """The v13 liquid ``pv`` Function1 sub-dict for an Antoine-family material.

    Returns None for any other model (the caller keeps its own form)."""
    if model not in MATERIAL_PRESSURE_MODELS:
        return None
    c = _antoine_entries(model, coeffs)
    if c['C'] == 0.0:
        return {'type': 'NSRDS1', 'a': c['A'], 'b': c['B'],
                'c': c.get('D', 0.0), 'd': c.get('E', 0.0), 'e': c.get('F', 0.0)}
    low = _number(Tt, 'the triple temperature', model)
    high = _number(Tc, 'the critical temperature', model)
    if not 0.0 < low < high:
        raise SaturationModelError(
            f'The {model} saturation pressure is written as a table from the triple '
            f'to the critical temperature, which needs 0 < Tt < Tc (got {low}, {high}).')
    n = max(50, min(1001, int(math.ceil(high - low)) + 1))
    rows = []
    for i in range(n):
        T = low + (high - low) * i / (n - 1)
        if c['C'] + T <= 0.0:
            raise SaturationModelError(
                f'The {model} saturation pressure has a pole at T = {-c["C"]} K, '
                f'inside the liquid range {low} .. {high} K.')
        p = (antoine_pressure(c['A'], c['B'], c['C'], T) if model == 'Antoine' else
             antoine_extended_pressure(c['A'], c['B'], c['C'], c['D'], c['E'], c['F'], T))
        rows.append(f'({T:.7g} {p:.8g})')
    # One row per line: a nested Python list serialises six lines per row.
    newline = chr(10)
    return {'type': 'table',
            'values': '(' + newline + '    ' + (newline + '    ').join(rows) + newline + ')'}


def table_rows(values: str) -> list[tuple[float, float]]:
    """The (T, value) rows of a ``liquid_pv_function1`` table string."""
    return [(float(a), float(b)) for a, b in re.findall(r'\(\s*([-+0-9.eE]+)\s+([-+0-9.eE]+)\s*\)', values)]


# --- GAP-V05-45: function1 saturation temperature -----------------------------
# v13 function1Temperature reads Tsat(p) as the Function1 "function" (pressure
# -> temperature; function1Temperature.C:54-56). It is offered as an inline
# Function1 table of (p [Pa] Tsat [K]) rows, a form Function1s::Table reads
# without a file. It is not in TEMPERATURE_MODELS / TEMPERATURE_CHOICES: those
# feed dialogs (the linearTsub diameter model) that have no table input.
FUNCTION1_TEMPERATURE = 'function1'
FUNCTION1_TEMPERATURE_CHOICE = ('Function1 table Tsat(p)', FUNCTION1_TEMPERATURE)


def function1_temperature_rows(text) -> list[tuple[float, float]]:
    """(p, Tsat) rows from ``'(1e5 372.76) (2e5 393.4)'`` or ``'1e5 372.76; 2e5 393.4'``."""
    numbers = [t for t in re.split(r'[\s,;()]+', str(text or '')) if t]
    if not numbers:
        raise SaturationModelError(
            'The function1 saturation model needs a table of (p Tsat) rows; '
            'it has no default in OpenFOAM v13.')
    if len(numbers) % 2:
        raise SaturationModelError(
            'The function1 saturation table needs pairs of numbers: p [Pa] then Tsat [K].')
    values = [_number(t, 'a table entry', 'function1') for t in numbers]
    rows = list(zip(values[0::2], values[1::2]))
    if any(b[0] <= a[0] for a, b in zip(rows, rows[1:])):
        raise SaturationModelError(
            'The function1 saturation table must list pressures in increasing order.')
    return rows


def function1_temperature_dict(text) -> dict:
    """``{type function1; function {type table; values ((p T) ...);}}``."""
    rows = function1_temperature_rows(text)
    body = ' '.join(f'({_fmt(p)} {_fmt(t)})' for p, t in rows)
    return {'type': FUNCTION1_TEMPERATURE,
            'function': {'type': 'table', 'values': f'({body})'}}
