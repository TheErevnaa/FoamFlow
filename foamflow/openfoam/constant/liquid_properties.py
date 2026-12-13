# -*- coding: utf-8 -*-
"""Generic v13 ``type liquid`` blocks with NSRDS / table Function1 coefficients.

Integration plan section 6 item 6 (ML-6.6). OpenFOAM v13 takes a liquid by a
dictionary in three places, and all three go through
``liquidProperties::New(const dictionary&)`` (liquidPropertiesNew.C:56-82), which
selects the class by the ``type`` entry, else by the dictionary's own name:

* the primary-region liquidThermo, ``properties liquid; mixture { <name> { ... } }``
  (thermophysicalPropertiesSelector.C:47-60, liquidThermos.C:51-57: both
  sensibleInternalEnergy and sensibleEnthalpy are compiled in);
* the cloud's ``liquids { <name> { ... } }`` (liquidMixtureProperties.C:45-63);
* the film region's ``physicalProperties``, which uses the same selector.

The generic class (liquid/liquid.C:44-79) reads the liquidProperties scalars
W Tc Pc Vc Zc Tt Pt Tb dipm omega delta (liquidProperties.C:72-83) and thirteen
``Function1<scalar>`` of T: rho pv hl Cp h Cpg B mu mug kappa kappag sigma D. A
function is taken ONLY when it is a sub-dictionary (``dict.isDict(name)``,
liquid.C:41-58); any other spelling, e.g. ``rho constant 1000;``, silently becomes
``Function1s::None``, which aborts with "Required function rho ... is not defined"
the first time it is evaluated (Function1/None/None.C:63-80). Every function here
is therefore written as ``name { type <Function1>; ... }`` (Function1New.C:39-59).

The NSRDS functions are ``NSRDS0..7`` and ``NSRDS14`` (no 8..13); their
coefficient names come from specie/thermophysicalFunctions/NSRDS/NSRDS*/NSRDS*.C,
the ``dict.lookup<scalar>(...)`` lines of each dictionary constructor.

CoreDB storage: the optional ``<liquidProperties>`` element of a material
(``liquidPropertiesType`` in foamflow.cfg.xsd). Each function element holds a
``type`` and one of ``coeffs`` (NSRDS: values in NSRDS_COEFFS order; polynomial:
"c0 e0 c1 e1 ..."), ``value`` (constant) or ``table`` rows (t, v). The other
scalars come from the material's existing leaves (molecularWeight,
criticalTemperature, ...); ``Zc``, ``dipm`` and ``delta`` may be stored in the
element, Zc is otherwise derived from Pc Vc / (R Tc) as the DPM writer always did.

This module imports nothing from thermophysical_properties at load time, so that
module can import it at its end.
"""

from __future__ import annotations

from typing import Callable, Iterable

from lxml import etree

#: The thirteen Function1 entries of liquid.C:65-79, in its order.
LIQUID_FUNCTION1_KEYS = ('rho', 'pv', 'hl', 'Cp', 'h', 'Cpg', 'B',
                         'mu', 'mug', 'kappa', 'kappag', 'sigma', 'D')

#: Coefficient names per NSRDS Function1, in the order the v13 dictionary
#: constructor looks them up (NSRDS0.C:71-76, NSRDS1.C:69-73, NSRDS2.C:67-70,
#: NSRDS3.C:67-70, NSRDS4.C:69-73, NSRDS5.C:67-70, NSRDS6.C:71-76,
#: NSRDS7.C:69-73, NSRDS14.C:69-73).
NSRDS_COEFFS = {
    'NSRDS0': ('a', 'b', 'c', 'd', 'e', 'f'),
    'NSRDS1': ('a', 'b', 'c', 'd', 'e'),
    'NSRDS2': ('a', 'b', 'c', 'd'),
    'NSRDS3': ('a', 'b', 'c', 'd'),
    'NSRDS4': ('a', 'b', 'c', 'd', 'e'),
    'NSRDS5': ('a', 'b', 'c', 'd'),
    'NSRDS6': ('Tc', 'a', 'b', 'c', 'd', 'e'),
    'NSRDS7': ('a', 'b', 'c', 'd', 'e'),
    'NSRDS14': ('Tc', 'a', 'b', 'c', 'd'),
}

#: Function1 types the <liquidProperties> element stores (XSD enumeration).
LIQUID_FUNCTION1_TYPES = ('constant', 'table', 'polynomial') + tuple(NSRDS_COEFFS)

#: What liquidPropertiesSelector evaluates for a primary-region / film liquidThermo:
#: density, heat capacity, enthalpy (h also fixes hf at construction,
#: liquid.C:80), viscosity and conductivity (liquid/liquidI.H:26-101).
PRIMARY_REQUIRED = ('rho', 'Cp', 'h', 'mu', 'kappa')

#: The liquidProperties scalars and the material leaf each comes from.
_SCALAR_LEAVES = (
    ('W', 'molecularWeight'),
    ('Tc', 'criticalTemperature'),
    ('Pc', 'criticalPressure'),
    ('Vc', 'criticalSpecificVolume'),
    ('Tt', 'tripleTemperature'),
    ('Pt', 'triplePressure'),
    ('Tb', 'normalBoilingTemperature'),
    ('omega', 'acentricFactor'),
)

ELEMENT = 'liquidProperties'
_NS = 'https://foamflow.org'


# --------------------------------------------------------------------------- #
# Function1 specs <-> v13 sub-dictionaries
# --------------------------------------------------------------------------- #

def function1Dict(spec) -> dict | None:
    """The v13 sub-dictionary of one liquid Function1, or None for no data.

    ``spec`` is either a dict ``{'type': ..., 'coeffs' | 'value' | 'values': ...}``
    or one of the ``(kind, payload)`` tuples DictionaryHelper.function1ScalarValue
    and _getEnthalpyValue return (constant / table / polynomial).
    """
    if spec is None:
        return None
    if isinstance(spec, tuple):
        kind, payload = spec
        spec = {'type': kind,
                {'constant': 'value', 'table': 'values', 'polynomial': 'coeffs'}.get(kind, 'coeffs'): payload}
    kind = spec.get('type')
    if kind == 'constant':
        return {'type': 'constant', 'value': spec['value']}
    if kind == 'table':
        values = spec['values']
        if isinstance(values, str):
            # FA-RL1-2: saturation_models.liquid_pv_function1 gives the Antoine
            # pv table as text rows "(T p)".
            from foamflow.base.saturation_models import table_rows
            values = table_rows(values)
        rows = [[t, v] for t, v in values]
        if not rows:
            raise ValueError('a liquid property table has no rows')
        return {'type': 'table', 'values': rows}
    if kind == 'polynomial':
        return {'type': 'polynomial', 'coeffs': _denseCoeffs(spec['coeffs'])}  # FA-RG4-2
    if kind in NSRDS_COEFFS:
        names = NSRDS_COEFFS[kind]
        # FA-RL1-2: liquid_pv_function1 gives the AntoineExtended (C == 0) pv
        # as a flat {type NSRDS1; a ..; b ..} sub-dict.
        coeffs = spec['coeffs'] if 'coeffs' in spec else {n: spec[n] for n in names if n in spec}
        if isinstance(coeffs, dict):
            missing = [n for n in names if n not in coeffs]
            if missing:
                raise ValueError(f'{kind} needs coefficients {", ".join(names)}; missing {", ".join(missing)}')
            values = [coeffs[n] for n in names]
        else:
            values = list(coeffs)
            if len(values) != len(names):
                raise ValueError(f'{kind} takes {len(names)} coefficients ({" ".join(names)}), '
                                 f'got {len(values)}')
        return {'type': kind, **dict(zip(names, values))}
    raise ValueError(f"'{kind}' is not a Function1 the generic v13 liquid can take here "
                     f"(one of {', '.join(LIQUID_FUNCTION1_TYPES)})")


def liquidFunction1Dicts(block: dict) -> dict:
    """Rewrite a liquid block's Function1 entries as v13 sub-dictionaries.

    Tuple-valued entries become ``{type ...}`` dictionaries. The placeholder zero
    constants the DPM writer used for functions it has no data for (Cpg, B, mug,
    kappag) are dropped: written as a tuple they were always Function1s::None in
    v13 (liquid.C:41-58), and no cloud model evaluates them, so dropping them
    keeps the run identical while every real property becomes readable.
    """
    out = {}
    for key, value in block.items():
        if key in LIQUID_FUNCTION1_KEYS:
            if key in ('Cpg', 'B', 'mug', 'kappag') and _isZeroConstant(value):
                continue
            value = function1Dict(value) if isinstance(value, (tuple, dict)) else value
            if value is None:
                continue
        out[key] = value
    return out


def _isZeroConstant(value) -> bool:
    if isinstance(value, tuple) and len(value) == 2 and value[0] == 'constant':
        try:
            return float(value[1]) == 0.0
        except (TypeError, ValueError):
            return False
    return False


# --------------------------------------------------------------------------- #
# CoreDB element
# --------------------------------------------------------------------------- #

def _text(db, xpath):
    try:
        if not db.exists(xpath):
            return None
        value = db.getValue(xpath)
    except (LookupError, TypeError, ValueError):
        return None
    value = (value or '').strip()
    return value or None


def hasGenericLiquid(db, path: str) -> bool:
    """True when the material at ``path`` carries at least one liquid Function1."""
    try:
        if not db.exists(path + '/' + ELEMENT):
            return False
    except (LookupError, TypeError, ValueError):
        return False
    return any(_text(db, f'{path}/{ELEMENT}/{key}/type') for key in LIQUID_FUNCTION1_KEYS)


def storedSpecs(db, path: str) -> dict:
    """The Function1 specs stored under ``<path>/liquidProperties``, keyed by property."""
    specs = {}
    base = f'{path}/{ELEMENT}'
    for key in LIQUID_FUNCTION1_KEYS:
        kind = _text(db, f'{base}/{key}/type')
        if not kind:
            continue
        if kind == 'constant':
            specs[key] = {'type': kind, 'value': _text(db, f'{base}/{key}/value')}
        elif kind == 'table':
            element = db.getElement(f'{base}/{key}/table')
            rows = []
            if element is not None:
                for row in element.findall(f'{{{_NS}}}row'):
                    rows.append([row.find(f'{{{_NS}}}t').text, row.find(f'{{{_NS}}}v').text])
            specs[key] = {'type': kind, 'values': rows}
        else:
            tokens = (_text(db, f'{base}/{key}/coeffs') or '').split()
            if kind == 'polynomial':
                if len(tokens) % 2:
                    raise ValueError(f"liquid property '{key}': polynomial coefficients are "
                                     f"'coefficient exponent' pairs")
                specs[key] = {'type': kind, 'coeffs': list(zip(tokens[0::2], tokens[1::2]))}
            else:
                specs[key] = {'type': kind, 'coeffs': tokens}
    return specs


def liquidPropertiesElement(specs: dict, *, Zc=None, dipm=None, delta=None) -> etree._Element:
    """The ``<liquidProperties>`` element for ``specs`` (as libraryLiquidSpecs returns).

    Add it to a material inside ``with coredb.CoreDB() as db:`` by
    ``db.addElement(MaterialDB.getXPath(mid), element)`` (or replaceElement).
    """
    def E(tag, text=None):
        e = etree.Element(f'{{{_NS}}}{tag}', nsmap={None: _NS})
        if text is not None:
            e.text = str(text)
        return e

    root = E(ELEMENT)
    for tag, value in (('Zc', Zc), ('dipm', dipm), ('delta', delta)):
        if value is not None:
            root.append(E(tag, _num(value)))
    for key in LIQUID_FUNCTION1_KEYS:
        spec = specs.get(key)
        if spec is None:
            continue
        function1Dict(spec)  # validates the shape before it is stored
        node = E(key)
        node.append(E('type', spec['type']))
        kind = spec['type']
        if kind == 'constant':
            node.append(E('value', _num(spec['value'])))
        elif kind == 'table':
            table = E('table')
            for t, v in spec['values']:
                row = E('row')
                row.append(E('t', _num(t)))
                row.append(E('v', _num(v)))
                table.append(row)
            node.append(table)
        elif kind == 'polynomial':
            node.append(E('coeffs', ' '.join(f'{_num(c)} {_num(e)}' for c, e in spec['coeffs'])))
        else:
            coeffs = spec['coeffs']
            if isinstance(coeffs, dict):
                coeffs = [coeffs[n] for n in NSRDS_COEFFS[kind]]
            node.append(E('coeffs', ' '.join(_num(c) for c in coeffs)))
        root.append(node)
    return root


def _num(value) -> str:
    if isinstance(value, float):
        return repr(value)
    return str(value)


# --------------------------------------------------------------------------- #
# Material library -> specs
# --------------------------------------------------------------------------- #

def libraryLiquidSpecs(model: dict, loadTable: Callable[[str], tuple[Iterable, Iterable]] | None = None) -> dict:
    """Specs for a library ``liquid.liquidProperties`` model (05_LIBRARY_FORMAT.md section 6).

    ``model[<prop>]`` is ``{"type": "NSRDS5", "coeffs": {...}}`` or a 1-D table
    ``{"type": "table", "npz": ..., "key": K, "n": n}`` whose arrays ``K.T`` / ``K.y``
    live in the entry's ``.models.npz``; ``loadTable(K)`` returns ``(T, y)``.
    Functions flagged ``invalid`` are refused, never stored. Returns
    ``{'specs': {...}, 'Zc': .., 'dipm': .., 'delta': ..}`` (dipm is 0 when the
    library has none: CoolProp gives no dipole moment and v13 never evaluates it
    for the generic class).
    """
    specs = {}
    for key in LIQUID_FUNCTION1_KEYS:
        entry = model.get(key)
        if not isinstance(entry, dict):
            continue
        if entry.get('invalid'):
            raise ValueError(f"liquid property '{key}' of this library entry is marked invalid")
        kind = entry.get('type')
        if kind == 'table':
            if loadTable is None:
                raise ValueError(f"liquid property '{key}' is a table; pass loadTable to read it")
            T, y = loadTable(entry['key'])
            rows = [[float(t), float(v)] for t, v in zip(T, y)]
            specs[key] = {'type': 'table', 'values': rows}
        elif kind in NSRDS_COEFFS:
            specs[key] = {'type': kind, 'coeffs': [float(entry['coeffs'][n]) for n in NSRDS_COEFFS[kind]]}
        elif kind == 'constant':
            specs[key] = {'type': kind, 'value': float(entry['value'])}
        else:
            raise ValueError(f"liquid property '{key}': library form '{kind}' has no writer")
        function1Dict(specs[key])
    return {
        'specs': specs,
        'Zc': model.get('Zc'),
        'dipm': model.get('dipm') if model.get('dipm') is not None else 0,
        'delta': model.get('delta') if model.get('delta') is not None else 0,
    }


# --------------------------------------------------------------------------- #
# The generic liquid block
# --------------------------------------------------------------------------- #

def genericLiquidDict(db, path: str, *, fallbacks: dict | None = None,
                      required: Iterable[str] = (), label: str = '') -> dict:
    """The v13 ``{type liquid; W ...; rho {...}; ...}`` block of the material at ``path``.

    Stored ``<liquidProperties>`` functions win; ``fallbacks`` (property ->
    spec or (kind, payload) tuple) fill the others. Functions with neither are
    left out (v13 None; harmless unless evaluated). ``required`` names functions
    the caller's solver evaluates: a missing one is refused here instead of
    aborting the run.
    """
    name = label or _text(db, path + '/name') or path
    block = {'type': 'liquid'}
    missing = []
    for key, leaf in _SCALAR_LEAVES:
        value = _text(db, f'{path}/{leaf}')
        if value is None:
            missing.append(leaf)
        block[key] = value
    if missing:
        raise ValueError(f"Material '{name}': the generic v13 liquid needs {', '.join(missing)} "
                         f"(liquidProperties.C:72-83).")
    base = f'{path}/{ELEMENT}'
    # The material stores m3/kg (Materials dialog); liquidProperties.H:191 Vc is m3/kmol.
    Vc = float(block['Vc']) * float(block['W'])
    Zc = _text(db, base + '/Zc')
    if Zc is None:
        from foamflow.base.material.material import UNIVERSAL_GAS_CONSTANT
        Zc = float(block['Pc']) * Vc / (UNIVERSAL_GAS_CONSTANT * float(block['Tc']))
    ordered = {'type': 'liquid', 'W': block['W'], 'Tc': block['Tc'], 'Pc': block['Pc'],
               'Vc': Vc, 'Zc': Zc, 'Tt': block['Tt'], 'Pt': block['Pt'], 'Tb': block['Tb'],
               'dipm': _text(db, base + '/dipm') or 0, 'omega': block['omega'],
               'delta': _text(db, base + '/delta') or 0}
    specs = storedSpecs(db, path)
    for key in LIQUID_FUNCTION1_KEYS:
        spec = specs.get(key)
        if spec is None and fallbacks:
            spec = fallbacks.get(key)
        sub = function1Dict(spec) if spec is not None else None
        if sub is not None:
            ordered[key] = sub
    absent = [k for k in required if k not in ordered]
    if absent:
        raise ValueError(f"Material '{name}': the generic v13 liquid has no {', '.join(absent)} "
                         f"function, which this solver evaluates (liquid/liquidI.H). Add it in "
                         f"the material's liquid properties.")
    return ordered


def constantFallbacks(db, path: str) -> dict:
    """Constant-coefficient fallbacks from the material's ordinary leaves."""
    out = {}
    for key, leaf in (('rho', 'density/constant'), ('Cp', 'specificHeat/constant'),
                      ('mu', 'transport/viscosity'), ('kappa', 'transport/thermalConductivity')):
        value = _text(db, f'{path}/{leaf}')
        if value is not None:
            out[key] = ('constant', value)
    return out


def slgLiquidBlock(db, path: str, legacy: dict) -> dict:
    """The cloud ``liquids { <name> {...} }`` entry of a droplet liquid material.

    ``legacy`` is the block _constructSLGThermo has always assembled from the
    material's constant / Function1Scalar leaves. With a stored
    ``<liquidProperties>`` element its functions win and ``legacy`` only fills
    the gaps; without one, ``legacy`` is written as before but with every
    function as a v13 sub-dictionary (liquidFunction1Dicts) and Vc in m3/kmol.

    Units: the material stores ``criticalSpecificVolume`` in m3/kg (Materials
    dialog label); liquidProperties.H:191 reads Vc in m3/kmol, and Zc =
    Pc Vc / (R Tc) with R in J/(kmol K) needs the same molar volume. The legacy
    block wrote the per-kg number under Vc and into Zc (a factor W off).
    """
    _refuseEmptyDropletInputs(db, path, legacy)  # DF-10 / DF-21 (GW.6 lane A)
    if hasGenericLiquid(db, path):
        fallbacks = {k: v for k, v in legacy.items() if k in LIQUID_FUNCTION1_KEYS
                     and not (k in ('Cpg', 'B', 'mug', 'kappag') and _isZeroConstant(v))}
        return genericLiquidDict(db, path, fallbacks=fallbacks)
    block = liquidFunction1Dicts(legacy)
    try:
        W, v = float(block['W']), float(block['Vc'])
        block['Vc'] = v * W
        from foamflow.base.material.material import UNIVERSAL_GAS_CONSTANT
        block['Zc'] = float(block['Pc']) * v * W / (UNIVERSAL_GAS_CONSTANT * float(block['Tc']))
    except (KeyError, TypeError, ValueError, ZeroDivisionError):
        pass
    return block


def _denseCoeffs(pairs) -> list:
    """(coefficient exponent) pairs as the plain list OpenFOAM 13 reads, where
    entry i multiplies x^i (Polynomial1.C:66-90). An exponent that is not a
    non-negative integer has no place in that list and is refused (FA-RG4-2).
    """
    terms = {}
    for c, e in pairs:
        exponent = float(e)
        if exponent < 0 or exponent != int(exponent):
            raise ValueError(f'a liquid polynomial exponent must be a whole number 0, 1, 2, ...; '
                             f'got {e}')
        terms[int(exponent)] = terms.get(int(exponent), 0.0) + float(c)
    if not terms:
        raise ValueError('a liquid polynomial has no coefficients')
    return [terms.get(i, 0.0) for i in range(max(terms) + 1)]


def _refuseEmptyDropletInputs(db, path: str, legacy: dict) -> None:
    """GW.6 lane A, DF-10 and DF-21 (owner yes 2026-12-07): no invented droplet-liquid input.

    v13 reads Tt, Pt and Tb of a liquid with ``dict.lookup`` and no default
    (src/thermophysicalModels/thermophysicalProperties/liquidProperties/liquidProperties/liquidProperties.C:78-80),
    and the cloud's liquid D is the mixture's Mass Diffusivity (thermophysical_properties._constructSLGThermo).
    A new material leaves them empty (no 298.15 K / 101325 Pa / 1e-10 m2/s guess), so the droplet case that reads
    them refuses an empty one here, with what to enter, instead of writing an empty keyword the solver stops on.
    The Tt / Pt / Tb of a material with a stored generic liquidProperties block are checked by genericLiquidDict.
    """
    name = _text(db, path + '/name') or path
    if not hasGenericLiquid(db, path):
        labels = {'Tt': 'Triple Point Temperature (K)', 'Pt': 'Triple Point Pressure (Pa)',
                  'Tb': 'Normal Boiling Temperature (K)'}
        empty = [label for key, label in labels.items() if str(legacy.get(key) if legacy.get(key) is not None
                                                                 else '').strip() == '']
        if empty:
            raise ValueError(
                f"Material '{name}' is a droplet liquid, and OpenFOAM v13 reads its {', '.join(empty)} with no "
                f"default (liquidProperties.C:78-80). Enter them in Materials > '{name}' (the library entry of the "
                f"liquid carries them).")
    D = legacy.get('D')
    value = D[1] if isinstance(D, tuple) and len(D) > 1 else D
    if D is not None and str(value if value is not None else '').strip() == '':
        raise ValueError(
            f"The droplet liquid '{name}' takes its mass diffusivity D from the carrier mixture's Mass Diffusivity, "
            f"which is empty. Enter it (m2/s) in Materials > the mixture > Mass Diffusivity; it has no default.")
