# -*- coding: utf-8 -*-
"""One material of the library (``foamflow-material/1``), loaded on demand.

Reads the entry JSON and, only when a table or curve is asked for, the
``.npz`` next to it (numpy only, ``allow_pickle=False``). No CoolProp.

The format is planning/material_library/05_LIBRARY_FORMAT.md; the public API is
summarised in API.md next to this file.
"""
from __future__ import annotations

import copy
import hashlib
import json
import math
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable

import numpy as np

from .bibtex import BibEntry

SCHEMA = 'foamflow-material/1'
DEFAULT_TOLERANCE = 0.005          # 0.5 % max relative error, the library's fit tolerance

SOURCE_SHIPPED = 'shipped'
SOURCE_USER = 'user'
SOURCE_CLASSIC = 'classic'
SOURCE_LABELS = {
    SOURCE_SHIPPED: 'FoamFlow library',
    SOURCE_USER: 'My library',
    SOURCE_CLASSIC: 'FoamFlow classic',
}

# Best first. 'unrated' = FoamFlow classic values, 'user' = user entry without a grade.
GRADES = ('reference', 'good', 'estimated', 'generic', 'low', 'unrated', 'user')

FLUID_PHASES = ('liquid', 'gas', 'supercritical')
MODEL_CATEGORIES = ('eos', 'thermo', 'transport', 'liquid', 'saturation', 'surfaceTension', 'mechanical')

GENERIC_HANDBOOK_LABEL = 'generic handbook, constant properties'
LAYER_LABEL = 'building layer/assembly: effective kappa, not a bulk solid'
SHADOW_LABEL = 'overrides the shipped entry with the same id'

# v13 runtime-selection status per form (01_OPENFOAM_V13_REQUIREMENTS.md section 0
# item 2; tools/material_library/derive.py PRECOMPILED). Used only when an
# entry does not carry its own `precompiled` flag (the 2-D rhoTabulated refs).
PRECOMPILED = {
    'rhoConst': True, 'perfectGas': True, 'incompressiblePerfectGas': False, 'Boussinesq': True,
    'rPolynomial': True, 'icoPolynomial': False, 'perfectFluid': False, 'adiabaticPerfectFluid': True,
    'PengRobinsonGas': False, 'icoTabulated': True, 'rhoTabulated': True,
    'hConst': True, 'eConst': True, 'hPolynomial': False, 'ePolynomial': False, 'janaf': True,
    'hIcoTabulated': True, 'hTabulated': True, 'eIcoTabulated': True,
    'const': True, 'sutherland': True, 'polynomial': False, 'logPolynomial': False, 'Andrade': False,
    'icoTabulatedTransport': True, 'tabulated': True,
    'liquidProperties': True, 'Antoine': True, 'AntoineExtended': True, 'function1Temperature': True,
    'constant': True, 'temperatureDependent': True,
    'constIsoSolid': True, 'constAnisoSolid': True, 'exponentialSolid': True, 'polynomialSolid': True,
    'tabulatedSolid': True, 'solidDisplacement': True,
}

#: Forms with v13 source that no shipped v13 library compiles (saturationModels/Make/files comments
#: AntoineExtended out): a model of such a form is never precompiled, whatever the JSON says, and no
#: case writer path writes it (saturation_models.NOT_COMPILED).
NOT_COMPILED_V13 = frozenset({'AntoineExtended'})

# Category of a form, used when the JSON has none (solid models, rhoTabulated).
FORM_CATEGORY = {
    'rhoConst': 'eos', 'perfectGas': 'eos', 'incompressiblePerfectGas': 'eos', 'Boussinesq': 'eos',
    'rPolynomial': 'eos', 'icoPolynomial': 'eos', 'perfectFluid': 'eos', 'adiabaticPerfectFluid': 'eos',
    'PengRobinsonGas': 'eos', 'icoTabulated': 'eos', 'rhoTabulated': 'eos',
    'hConst': 'thermo', 'eConst': 'thermo', 'hPolynomial': 'thermo', 'ePolynomial': 'thermo',
    'janaf': 'thermo', 'hIcoTabulated': 'thermo', 'eIcoTabulated': 'thermo', 'hTabulated': 'thermo',
    'const': 'transport', 'sutherland': 'transport', 'polynomial': 'transport',
    'logPolynomial': 'transport', 'Andrade': 'transport', 'icoTabulatedTransport': 'transport',
    'tabulated': 'transport',
    'liquidProperties': 'liquid',
    'Antoine': 'saturation', 'AntoineExtended': 'saturation', 'function1Temperature': 'saturation',
    'constant': 'surfaceTension', 'temperatureDependent': 'surfaceTension',
    'constIsoSolid': 'transport', 'constAnisoSolid': 'transport', 'exponentialSolid': 'transport',
    'polynomialSolid': 'transport', 'tabulatedSolid': 'transport', 'solidDisplacement': 'mechanical',
}

SOLID_FORMS = frozenset({'constIsoSolid', 'constAnisoSolid', 'exponentialSolid', 'polynomialSolid',
                         'tabulatedSolid', 'solidDisplacement', 'eConst', 'ePolynomial', 'eIcoTabulated',
                         'ePower', 'rhoConst'})

# The v13 keyword set of each form, in v13 order. `parameters()` returns exactly
# these keys (those present in the entry). Tables come back as Table1D/Table2D.
PARAMETERS = {
    'rhoConst': ('rho',), 'perfectGas': (), 'incompressiblePerfectGas': ('pRef',),
    'Boussinesq': ('rho0', 'T0', 'beta'), 'rPolynomial': ('C',), 'icoPolynomial': ('rhoCoeffs',),
    'perfectFluid': ('R', 'rho0'), 'adiabaticPerfectFluid': ('p0', 'rho0', 'gamma', 'B'),
    'PengRobinsonGas': ('Tc', 'Vc', 'Pc', 'omega'), 'icoTabulated': ('rho',), 'rhoTabulated': ('rho',),
    'hConst': ('Cp', 'hf', 'Tref'), 'eConst': ('Cv', 'hf', 'Tref'),
    'hPolynomial': ('CpCoeffs', 'hf', 'sf'), 'ePolynomial': ('CvCoeffs', 'hf', 'sf'),
    'janaf': ('Tlow', 'Thigh', 'Tcommon', 'lowCpCoeffs', 'highCpCoeffs'),
    'hIcoTabulated': ('hf', 'sf', 'Cp'), 'eIcoTabulated': ('hf', 'sf', 'Cv'),
    'hTabulated': ('hf', 'sf', 'hs', 'Cp', 'Cv'),
    'const': ('mu', 'kappa', 'Pr'), 'sutherland': ('As', 'Ts'),
    'polynomial': ('muCoeffs', 'kappaCoeffs'), 'logPolynomial': ('muLogCoeffs', 'kappaLogCoeffs'),
    'Andrade': ('muCoeffs', 'kappaCoeffs'), 'icoTabulatedTransport': ('mu', 'kappa'),
    'tabulated': ('mu', 'kappa'),
    'liquidProperties': ('W', 'Tc', 'Pc', 'Vc', 'Zc', 'Tt', 'Pt', 'Tb', 'dipm', 'omega', 'delta',
                         'rho', 'pv', 'hl', 'Cp', 'h', 'Cpg', 'B', 'mu', 'mug', 'kappa', 'kappag', 'sigma'),
    'Antoine': ('A', 'B', 'C'), 'AntoineExtended': ('A', 'B', 'C', 'D', 'E', 'F'),
    'function1Temperature': ('values',), 'constant': ('sigma',), 'temperatureDependent': ('values',),
    'constIsoSolid': ('kappa',), 'constAnisoSolid': ('kappa',),
    'exponentialSolid': ('kappa0', 'n0', 'Tref'), 'polynomialSolid': ('kappaCoeffs',),
    'tabulatedSolid': ('kappa',), 'solidDisplacement': ('E', 'nu', 'alphav'),
    'ePower': ('C0', 'n0', 'Tref', 'hf'),
}

# Forms whose table reference sits at the top level of the model dict.
_TOP_LEVEL_TABLE = {'rhoTabulated': 'rho', 'function1Temperature': 'values', 'temperatureDependent': 'values'}

# Library form name -> the word v13 reads in thermoType (only where they differ).
V13_NAMES = {'icoTabulatedTransport': 'icoTabulated', 'liquidProperties': 'liquid'}

_X_PREFIX = re.compile(r'^x=([0-9.eE+-]+)\.(.+)$')


class LibraryDataError(ValueError):
    """The entry or its npz is malformed (missing key, bad schema...)."""


# ----------------------------------------------------------------------------- tables
@dataclass(frozen=True, eq=False)
class Table1D:
    """y(x), x = temperature [K] (saturation: pressure [Pa] -> Tsat)."""
    x: np.ndarray
    y: np.ndarray

    def __post_init__(self):
        object.__setattr__(self, 'x', np.asarray(self.x, dtype=float))
        object.__setattr__(self, 'y', np.asarray(self.y, dtype=float))
        if self.x.shape != self.y.shape or self.x.ndim != 1:
            raise LibraryDataError(f'Table1D needs two 1-D arrays of equal length, got {self.x.shape} '
                                   f'and {self.y.shape}')

    @property
    def finite(self) -> bool:
        return bool(np.isfinite(self.x).all() and np.isfinite(self.y).all())

    def to_pairs(self) -> list[list[float]]:
        return [[float(a), float(b)] for a, b in zip(self.x, self.y)]

    def __len__(self):
        return int(self.x.size)


@dataclass(frozen=True, eq=False)
class Table2D:
    """v13 UniformTable2: ``low (p T); high (p T); values m n`` (rows = p)."""
    low: tuple
    high: tuple
    values: np.ndarray

    def __post_init__(self):
        object.__setattr__(self, 'low', (float(self.low[0]), float(self.low[1])))
        object.__setattr__(self, 'high', (float(self.high[0]), float(self.high[1])))
        values = np.asarray(self.values, dtype=float)
        if values.ndim != 2 or values.shape[0] < 2 or values.shape[1] < 2:
            raise LibraryDataError(f'Table2D needs an m x n array with m, n >= 2, got {values.shape}')
        object.__setattr__(self, 'values', values)

    @property
    def shape(self) -> tuple:
        return self.values.shape

    @property
    def p_axis(self) -> np.ndarray:
        return np.linspace(self.low[0], self.high[0], self.values.shape[0])

    @property
    def T_axis(self) -> np.ndarray:
        return np.linspace(self.low[1], self.high[1], self.values.shape[1])

    @property
    def finite(self) -> bool:
        return bool(np.isfinite(self.values).all())


# ----------------------------------------------------------------------------- small records
@dataclass(frozen=True)
class Reference:
    role: str                 # 'eos', 'viscosity', 'data', 'phaseChange.T_melt', ...
    key: str                  # BibTeX key
    entry: BibEntry | None    # None when no .bib file defines the key

    @property
    def citation(self) -> str:
        return self.entry.citation() if self.entry else self.key

    @property
    def doi(self) -> str | None:
        return self.entry.doi if self.entry else None


@dataclass(frozen=True)
class IsobarInfo:
    p: float
    phase: str
    T_range: tuple
    n: int
    Tsat: float | None


@dataclass(frozen=True)
class DataPoints:
    """Raw (T, value[, p]) points a user saved with an entry."""
    name: str
    property: str
    T: np.ndarray
    values: np.ndarray
    p: float | np.ndarray | None = None
    unit: str | None = None
    source: str | None = None
    note: str | None = None


@dataclass(frozen=True)
class ModelChoice:
    """Result of ``MaterialEntry.best_model`` (decision D3)."""
    model: 'LibraryModel'
    meets_tolerance: bool
    needs_compiler: bool
    reason: str


# ----------------------------------------------------------------------------- one model
class LibraryModel:
    """One entry of ``models`` (``<phase>.<form>``, ``x=<x>.<phase>.<form>`` or a solid form).

    Attributes are read-only views of the JSON; ``parameters()`` resolves the
    tables from the npz.
    """

    def __init__(self, key: str, data: dict, resolver: Callable[[str, str], np.ndarray] | None,
                 *, solid_entry: bool = False):
        self.key = key
        self.raw = data
        self._resolver = resolver
        rest = key
        self.fraction: float | None = None
        m = _X_PREFIX.match(key)
        if m:
            self.fraction = float(m.group(1))
            rest = m.group(2)
        if '.' in rest:
            prefix, form = rest.split('.', 1)
        else:
            prefix, form = None, rest
        self.form = form
        self.v13_name = V13_NAMES.get(form, form)
        self.category = data.get('category') or FORM_CATEGORY.get(form)
        if prefix in FLUID_PHASES:
            self.phase = prefix
        elif prefix is None and (solid_entry or form in SOLID_FORMS):
            self.phase = 'solid'
        else:
            self.phase = None           # saturation.*, surfaceTension.*
            if prefix in ('saturation', 'surfaceTension') and not data.get('category'):
                self.category = prefix
        tr = data.get('T_range')
        if tr is None and form in _TOP_LEVEL_TABLE and 'low' in data:
            tr = [data['low'][1], data['high'][1]]
        self.T_range: tuple | None = (float(tr[0]), float(tr[1])) if tr else None
        p = data.get('p')
        if p is None and form == 'rhoTabulated' and 'low' in data:
            p = [data['low'][0], data['high'][0]]
        self.p = tuple(p) if isinstance(p, list) else p
        err = data.get('max_rel_err', data.get('max_rel_err_cp'))
        self.max_rel_err: float | None = None if err is None else float(err)
        rms = data.get('rms_rel_err', data.get('rms_rel_err_cp'))
        self.rms_rel_err: float | None = None if rms is None else float(rms)
        mt = data.get('meets_tolerance')
        self.meets_tolerance: bool | None = None if mt is None else bool(mt)
        pre = data.get('precompiled')
        self.precompiled: bool = bool(PRECOMPILED.get(form, False) if pre is None else pre)
        if form in NOT_COMPILED_V13:                 # the shipped JSON still says True (ml-regen fixes it)
            self.precompiled = False
        self.origin: str | None = data.get('origin')
        self.invalid: str | None = data.get('invalid') or None
        notes = []
        for k in ('note', 'notes'):
            v = data.get(k)
            if isinstance(v, str):
                notes.append(v)
            elif isinstance(v, list):
                notes.extend(str(x) for x in v)
        self.notes: list[str] = notes

    # -- convenience
    @property
    def usable(self) -> bool:
        """False for models flagged invalid; such models are never offered."""
        return self.invalid is None

    @property
    def needs_compiler(self) -> bool:
        return not self.precompiled

    @property
    def not_in_v13(self) -> bool:
        """True for a form no shipped v13 library compiles (AntoineExtended): the case never uses it."""
        return self.form in NOT_COMPILED_V13

    def property_errors(self) -> dict:
        """Per-property max relative errors when the model covers several (mu/kappa)."""
        out = {}
        for k, v in self.raw.items():
            if k.endswith('_max_rel_err') and v is not None:
                out[k[:-len('_max_rel_err')]] = float(v)
        return out

    def covers(self, T_low: float, T_high: float) -> bool:
        if self.T_range is None:
            return True                      # constant model, no stated range
        return self.T_range[0] <= T_low and T_high <= self.T_range[1]

    def parameter_names(self) -> tuple:
        names = PARAMETERS.get(self.form)
        if names is None:
            return tuple(k for k in self.raw if k not in _META_KEYS)
        return tuple(n for n in names if n in self.raw or _TOP_LEVEL_TABLE.get(self.form) == n)

    def table_refs(self) -> list[tuple[str, dict]]:
        """(parameter path, npz reference) for every npz-backed table."""
        refs = []
        top = _TOP_LEVEL_TABLE.get(self.form)
        if top and 'npz' in self.raw:
            refs.append((top, self.raw))
        for name in self.parameter_names():
            v = self.raw.get(name)
            if isinstance(v, dict):
                if 'npz' in v and 'key' in v:
                    refs.append((name, v))
                elif v.get('type') == 'table' and 'npz' in v:
                    refs.append((name, v))
        return refs

    def parameters(self, resolve_tables: bool = True) -> dict:
        """The v13 keywords of this form with their values.

        Scalars and coefficient lists as in the JSON; 1-D tables as
        :class:`Table1D`; 2-D tables as :class:`Table2D`; liquidProperties
        functions as ``{'type': 'NSRDS5', 'coeffs': {...}}`` or
        ``{'type': 'table', 'values': Table1D}``. Raises LibraryDataError for a
        missing npz array.
        """
        out = {}
        top = _TOP_LEVEL_TABLE.get(self.form)
        for name in self.parameter_names():
            if name == top and 'npz' in self.raw:
                out[name] = self._table(self.raw) if resolve_tables else dict(self.raw)
                continue
            v = self.raw.get(name)
            out[name] = self._resolve_value(v) if resolve_tables else copy.deepcopy(v)
        return out

    def _resolve_value(self, v):
        if isinstance(v, dict):
            if v.get('type') == 'table':
                d = {k: copy.deepcopy(x) for k, x in v.items() if k not in ('npz', 'key', 'n', 'values')}
                if 'npz' in v:
                    d['values'] = self._table(v)
                elif 'values' in v:
                    d['values'] = _pairs_to_table(v['values'])
                return d
            if 'npz' in v and 'key' in v:
                return self._table(v)
            return copy.deepcopy(v)
        if isinstance(v, list) and v and all(isinstance(r, (list, tuple)) and len(r) == 2 for r in v):
            return _pairs_to_table(v)
        return copy.deepcopy(v)

    def _table(self, ref: dict):
        if self._resolver is None:
            raise LibraryDataError(f'{self.key}: no npz resolver for table {ref.get("key")}')
        key, npz = ref['key'], ref['npz']
        if 'low' in ref and 'high' in ref:
            return Table2D(low=tuple(ref['low']), high=tuple(ref['high']), values=self._resolver(npz, key))
        return Table1D(x=self._resolver(npz, f'{key}.T'), y=self._resolver(npz, f'{key}.y'))

    def __repr__(self):
        return (f'LibraryModel({self.key!r}, category={self.category!r}, max_rel_err={self.max_rel_err}, '
                f'precompiled={self.precompiled}, invalid={self.invalid!r})')


_META_KEYS = frozenset({
    'T_range', 'p', 'max_rel_err', 'rms_rel_err', 'meets_tolerance', 'precompiled', 'origin',
    'category', 'note', 'notes', 'invalid', 'error_audit', 'ref_audit', 'order', 'T_used',
    'h_max_abs_err', 'mu_order', 'kappa_order', 'mu_max_rel_err', 'kappa_max_rel_err',
    'meets_tolerance_kappa', 'source',
})


def _pairs_to_table(rows) -> Table1D:
    arr = np.asarray(rows, dtype=float)
    return Table1D(x=arr[:, 0], y=arr[:, 1])


# ----------------------------------------------------------------------------- classification
def classify(category: str, subcategory: str | None, phases: Iterable[str], flags: dict | None,
             source_tool: str | None = None) -> dict:
    """Browser placement of one index record.

    Returns ``{'category', 'phases', 'labels', 'group'}``. The 81 ht entries
    flagged ``not_a_solid`` never appear as bulk solids: the 6 gas-layer and
    3 liquid-water design values become ``fluid/generic`` gas/liquid entries,
    the 44 ASHRAE layer/assembly entries (kappa = thickness / R-value) become
    ``solid/layer`` in their own group. All 81 carry the label
    "generic handbook, constant properties".
    """
    flags = flags or {}
    phases = list(phases or [])
    labels: list[str] = []
    if category == 'solid' and flags.get('not_a_solid'):
        reason = str(flags.get('not_a_solid_reason') or '').lower()
        labels.append(GENERIC_HANDBOOK_LABEL)
        if 'gas' in reason and 'layer/assembly' not in reason:
            return {'category': 'fluid/generic', 'phases': ['gas'], 'labels': labels,
                    'group': GROUP_GENERIC_FLUIDS}
        if 'liquid' in reason or 'water' in reason:
            return {'category': 'fluid/generic', 'phases': ['liquid'], 'labels': labels,
                    'group': GROUP_GENERIC_FLUIDS}
        labels.append(LAYER_LABEL)
        return {'category': 'solid/layer', 'phases': ['solid'], 'labels': labels, 'group': GROUP_LAYERS}
    return {'category': category, 'phases': phases, 'labels': labels,
            'group': group_of(category, subcategory, source_tool)}


GROUP_PURE = 'Pure fluids'
GROUP_MIXTURES = 'Mixtures and refrigerant blends'
GROUP_INCOMP = 'Incompressible liquids'
GROUP_SOLUTIONS = 'Solutions (brines, glycols)'
GROUP_HUMID_AIR = 'Humid air'
GROUP_GENERIC_FLUIDS = 'Generic handbook fluids'
GROUP_METALS = 'Solids: metals and alloys'
GROUP_CRYO = 'Solids: cryogenic (NIST)'
GROUP_BUILDING = 'Solids: building and insulation'
GROUP_SOLID_OTHER = 'Solids: other'
GROUP_LAYERS = 'Building layers and assemblies'
GROUP_SPECIES = 'Gas species (NASA Glenn)'
GROUP_CLASSIC = 'FoamFlow classic'
GROUP_OTHER = 'Other'

GROUPS = (GROUP_PURE, GROUP_MIXTURES, GROUP_INCOMP, GROUP_SOLUTIONS, GROUP_HUMID_AIR,
          GROUP_GENERIC_FLUIDS, GROUP_METALS, GROUP_CRYO, GROUP_BUILDING, GROUP_SOLID_OTHER,
          GROUP_LAYERS, GROUP_SPECIES, GROUP_CLASSIC, GROUP_OTHER)

CATEGORIES = ('fluid/pure', 'fluid/pseudo-pure', 'fluid/mixture', 'fluid/incompressible',
              'fluid/solution', 'fluid/humid-air', 'fluid/generic', 'solid', 'solid/layer',
              'species/gas', 'classic')


def group_of(category: str, subcategory: str | None = None, source_tool: str | None = None) -> str:
    if category in ('fluid/pure', 'fluid/pseudo-pure'):
        return GROUP_PURE
    if category == 'fluid/mixture':
        return GROUP_MIXTURES
    if category == 'fluid/incompressible':
        return GROUP_INCOMP
    if category == 'fluid/solution':
        return GROUP_SOLUTIONS
    if category == 'fluid/humid-air':
        return GROUP_HUMID_AIR
    if category == 'fluid/generic':
        return GROUP_GENERIC_FLUIDS
    if category == 'solid/layer':
        return GROUP_LAYERS
    if category == 'species/gas':
        return GROUP_SPECIES
    if category == 'classic':
        return GROUP_CLASSIC
    if category == 'solid':
        if source_tool and 'nist' in source_tool.lower():
            return GROUP_CRYO
        if subcategory in ('metal', 'alloy'):
            return GROUP_METALS
        if subcategory in ('building', 'insulation', 'wood', 'stone'):
            return GROUP_BUILDING
        return GROUP_SOLID_OTHER
    return GROUP_OTHER


def normalise_formula(formula: str | None) -> str | None:
    """'H_{2}O_{1}' -> 'H2O'; 'CH4' -> 'CH4'."""
    if not formula:
        return None
    f = re.sub(r'[_{}\s]', '', str(formula))
    f = re.sub(r'([A-Z][a-z]?)1(?![0-9])', r'\1', f)
    return f


# ----------------------------------------------------------------------------- the entry
class MaterialEntry:
    """One material, from the shipped library, the user library or FoamFlow classic."""

    def __init__(self, data: dict, *, base_dir: Path | None = None, source: str = SOURCE_SHIPPED,
                 file: Path | None = None, bib_lookup: Callable[[str], BibEntry | None] | None = None,
                 placement: dict | None = None, shadows: str | None = None, sha256: str | None = None):
        if data.get('schema') != SCHEMA:
            raise LibraryDataError(f'{file or data.get("id")}: schema {data.get("schema")!r} is not {SCHEMA!r}')
        if not data.get('id'):
            raise LibraryDataError(f'{file}: entry has no id')
        self._data = data
        self._base_dir = Path(base_dir) if base_dir else (Path(file).parent if file else None)
        self.source = source
        self.file = Path(file) if file else None
        self.sha256 = sha256
        self.shadows = shadows
        self._bib_lookup = bib_lookup
        self._arrays: dict[tuple[str, str], np.ndarray] = {}
        self._models: dict[str, LibraryModel] | None = None
        self._grid: dict | None = None
        is_solid = data.get('category') == 'solid'
        flags = data.get('flags') or {}
        if placement is None:
            phases = data.get('phases') or _infer_phases(data)
            placement = classify(data.get('category'), data.get('subcategory'), phases, flags,
                                 (data.get('source') or {}).get('tool'))
        self._placement = placement
        self._solid_entry = is_solid

    # ------------------------------------------------------------- construction
    @classmethod
    def from_file(cls, path: Path, *, source: str = SOURCE_SHIPPED, bib_lookup=None,
                  placement: dict | None = None, shadows: str | None = None) -> 'MaterialEntry':
        path = Path(path)
        raw = path.read_bytes()
        try:
            data = json.loads(raw.decode('utf-8'))
        except (UnicodeDecodeError, json.JSONDecodeError) as e:
            raise LibraryDataError(f'{path}: not a valid JSON entry ({e})') from e
        return cls(data, file=path, source=source, bib_lookup=bib_lookup, placement=placement,
                   shadows=shadows, sha256=hashlib.sha256(raw).hexdigest())

    # ------------------------------------------------------------- identity
    @property
    def id(self) -> str:
        return self._data['id']

    @property
    def name(self) -> str:
        return self._data.get('name') or self.id

    @property
    def aliases(self) -> list[str]:
        return list(self._data.get('aliases') or [])

    @property
    def category(self) -> str:
        """Browser category (see ``classify``); ``library_category`` is the JSON value."""
        return self._placement['category']

    @property
    def library_category(self) -> str:
        return self._data.get('category')

    @property
    def subcategory(self) -> str | None:
        return self._data.get('subcategory')

    @property
    def group(self) -> str:
        return self._placement['group']

    @property
    def phases(self) -> list[str]:
        return list(self._placement['phases'])

    @property
    def labels(self) -> list[str]:
        labels = list(self._placement.get('labels') or [])
        if self.shadows:
            labels.append(SHADOW_LABEL)
        return labels

    @property
    def source_label(self) -> str:
        return SOURCE_LABELS.get(self.source, self.source)

    @property
    def formula(self) -> str | None:
        return self._data.get('formula')

    @property
    def formula_plain(self) -> str | None:
        return normalise_formula(self.formula)

    @property
    def cas(self) -> str | None:
        return self._data.get('cas')

    @property
    def source_info(self) -> dict:
        return copy.deepcopy(self._data.get('source') or {})

    @property
    def note(self) -> str | None:
        return self._data.get('note')

    @property
    def notes(self) -> list[str]:
        n = self._data.get('notes')
        if isinstance(n, str):
            return [n]
        return [str(x) for x in (n or [])]

    @property
    def classic_name(self) -> str | None:
        """FoamFlow classic: the key in materials.yaml (for the existing classic add path)."""
        return (self._data.get('classic') or {}).get('name')

    @property
    def raw(self) -> dict:
        """Deep copy of the entry JSON (in-memory for classic entries)."""
        return copy.deepcopy(self._data)

    @property
    def base_dir(self) -> Path | None:
        return self._base_dir

    # ------------------------------------------------------------- data blocks
    @property
    def constants(self) -> dict:
        return copy.deepcopy(self._data.get('constants') or {})

    @property
    def availability(self) -> dict:
        return copy.deepcopy(self._data.get('availability') or {})

    @property
    def derived(self) -> dict:
        return copy.deepcopy(self._data.get('derived') or {})

    def state(self, phase: str, fraction: float | None = None) -> dict | None:
        """The derived default state of a phase (``derived[phase]``); solutions per fraction."""
        derived = self._data.get('derived') or {}
        if fraction is not None:
            derived = derived.get(_fraction_key(fraction, derived)) or {}
        s = derived.get(phase)
        return copy.deepcopy(s) if isinstance(s, dict) else None

    @property
    def functions(self) -> dict:
        """Solids: source functions (``kappa``/``cp`` forms) as in the JSON."""
        return copy.deepcopy(self._data.get('functions') or {})

    @property
    def phase_change(self) -> dict | None:
        pc = self._data.get('phaseChange')
        return copy.deepcopy(pc) if pc else None

    @property
    def quality(self) -> dict:
        return copy.deepcopy(self._data.get('quality') or {})

    @property
    def grade(self) -> str:
        q = self._data.get('quality') or {}
        if q.get('overall'):
            return q['overall']
        return {SOURCE_CLASSIC: 'unrated', SOURCE_USER: 'user'}.get(self.source, 'unrated')

    @property
    def property_grades(self) -> dict:
        bp = (self._data.get('quality') or {}).get('by_property') or {}
        return {k: v.get('grade') for k, v in bp.items() if isinstance(v, dict)}

    @property
    def cautions(self) -> list[str]:
        """Quality cautions plus the placement labels (generic handbook, layer)."""
        out = list((self._data.get('quality') or {}).get('cautions') or [])
        for label in self._placement.get('labels') or []:
            if not any(label in c for c in out):
                out.append(label)
        return out

    @property
    def bib(self) -> dict[str, BibEntry]:
        """BibTeX entries carried inside the entry (user entries)."""
        return {k: BibEntry.from_dict(k, v) for k, v in (self._data.get('bib') or {}).items()}

    def _lookup(self, key: str) -> BibEntry | None:
        own = (self._data.get('bib') or {}).get(key)
        if own:
            return BibEntry.from_dict(key, own)
        return self._bib_lookup(key) if self._bib_lookup else None

    @property
    def references(self) -> list[Reference]:
        """Every cited key with its resolved BibTeX entry (None if unresolved)."""
        out: list[Reference] = []
        seen = set()

        def add(role, value):
            keys, _notes = _split_refs(value, self._lookup, role)
            for key in keys:
                if (role, key) not in seen:
                    seen.add((role, key))
                    out.append(Reference(role=role, key=key, entry=self._lookup(key)))

        for role, value in (self._data.get('references') or {}).items():
            add(role, value)
        pc = self._data.get('phaseChange') or {}
        for prop in ('T_melt', 'T_solidus', 'T_liquidus', 'latent_heat_fusion'):
            v = pc.get(prop)
            if isinstance(v, dict):
                add(f'phaseChange.{prop}', v.get('source'))
        return out

    @property
    def reference_notes(self) -> dict:
        """Free text found in ``references`` that is not a BibTeX key (handbook names,
        NASA reference codes, URLs of source pages), per role."""
        out = {}
        for role, value in (self._data.get('references') or {}).items():
            _keys_, notes = _split_refs(value, self._lookup, role)
            if notes:
                out[role] = '; '.join(notes)
        return out

    # ------------------------------------------------------------- npz access
    def _npz_path(self, name: str) -> Path:
        if self._base_dir is None:
            raise LibraryDataError(f'{self.id}: entry has no directory for {name}')
        path = (self._base_dir / name).resolve()
        if path.parent != self._base_dir.resolve():
            raise LibraryDataError(f'{self.id}: npz reference {name!r} leaves the entry directory')
        return path

    def array(self, npz: str, key: str) -> np.ndarray:
        """One array from an npz next to the entry (cached; file closed after read)."""
        ck = (npz, key)
        if ck not in self._arrays:
            path = self._npz_path(npz)
            if not path.is_file():
                raise LibraryDataError(f'{self.id}: {npz} not found (Git LFS checkout?)')
            with np.load(path, allow_pickle=False) as z:
                if key not in z.files:
                    raise LibraryDataError(f'{self.id}: array {key!r} missing from {npz}')
                self._arrays[ck] = np.asarray(z[key])
        return self._arrays[ck]

    def npz_keys(self, npz: str) -> list[str]:
        path = self._npz_path(npz)
        if not path.is_file():
            return []
        with np.load(path, allow_pickle=False) as z:
            return list(z.files)

    # ------------------------------------------------------------- models
    def _build_models(self) -> dict[str, LibraryModel]:
        models: dict[str, LibraryModel] = {}
        generic_fluid = self.category == 'fluid/generic'
        for key, data in (self._data.get('models') or {}).items():
            if not isinstance(data, dict):
                continue                 # null = form not available for this material
            model = LibraryModel(key, data, self.array, solid_entry=self._solid_entry)
            if generic_fluid and model.phase == 'solid':
                model.invalid = ('solid model form on a generic handbook fluid value; use the constants '
                                 '(rho, cp, kappa) instead')
            if model.invalid is None:
                try:
                    for name, ref in model.table_refs():
                        table = model._table(ref)
                        if not table.finite:
                            model.invalid = f'non-finite values in {name} table'
                            break
                except LibraryDataError as e:
                    model.invalid = str(e)
            models[key] = model
        return models

    def all_models(self) -> dict[str, LibraryModel]:
        """Every non-null model, including invalid ones (for QA and display of why)."""
        if self._models is None:
            self._models = self._build_models()
        return dict(self._models)

    def model(self, key: str) -> LibraryModel | None:
        return self.all_models().get(key)

    def models(self, *, phase: str | None = None, category: str | None = None, form: str | None = None,
               fraction: float | None = None, precompiled_only: bool = False,
               meets_tolerance_only: bool = False, include_invalid: bool = False) -> list[LibraryModel]:
        """Models offered to the user. Invalid models are excluded unless ``include_invalid``.

        ``fraction``: for solutions, the concentration; models of other
        fractions are excluded. Without ``fraction`` all fractions are returned.
        """
        out = []
        for m in self.all_models().values():
            if not include_invalid and not m.usable:
                continue
            if phase is not None and m.phase != phase:
                continue
            if category is not None and m.category != category:
                continue
            if form is not None and m.form != form:
                continue
            if fraction is not None and (m.fraction is None or not math.isclose(m.fraction, fraction, rel_tol=1e-9)):
                continue
            if precompiled_only and not m.precompiled:
                continue
            if meets_tolerance_only and not m.meets_tolerance:
                continue
            out.append(m)
        return out

    @property
    def fractions(self) -> list[float]:
        """Solutions: the concentrations that have models (sorted)."""
        xs = {m.fraction for m in self.all_models().values() if m.fraction is not None}
        return sorted(xs)

    @property
    def fraction_basis(self) -> str | None:
        return (self._data.get('constants') or {}).get('fractionBasis')

    def best_model(self, category: str, phase: str | None = None, *, fraction: float | None = None,
                   T_window: tuple | None = None, tolerance: float | None = None,
                   precompiled_only: bool = False) -> ModelChoice | None:
        """Decision D3: the best precompiled model meeting tolerance over the window.

        Candidates: usable models of ``category``/``phase``/``fraction`` whose
        T_range covers ``T_window`` (models without a range cover any window).
        1. precompiled and within tolerance -> the lowest max_rel_err;
        2. else (unless ``precompiled_only``) any model within tolerance -> the
           lowest max_rel_err (``needs_compiler`` True when not precompiled);
        3. else the most accurate candidate, ``meets_tolerance`` False.
        Tolerance: ``max_rel_err <= tolerance``; with ``tolerance=None`` the
        stored ``meets_tolerance`` flag (0.5 %) decides. Unknown errors sort last.
        """
        cands = self.models(phase=phase, category=category, fraction=fraction, precompiled_only=precompiled_only)
        if T_window is not None:
            cands = [m for m in cands if m.covers(float(T_window[0]), float(T_window[1]))]
        if not cands:
            return None

        def meets(m: LibraryModel) -> bool:
            if tolerance is None:
                return bool(m.meets_tolerance)
            return m.max_rel_err is not None and m.max_rel_err <= tolerance

        def err(m: LibraryModel) -> float:
            return m.max_rel_err if m.max_rel_err is not None else math.inf

        pre_ok = sorted((m for m in cands if m.precompiled and meets(m)), key=err)
        if pre_ok:
            return ModelChoice(pre_ok[0], True, False, 'best precompiled model within tolerance')
        any_ok = sorted((m for m in cands if meets(m)), key=err)
        if any_ok:
            m = any_ok[0]
            return ModelChoice(m, True, not m.precompiled,
                               'no precompiled model meets the tolerance; this one needs the OpenFOAM '
                               'run-time compiler' if not m.precompiled else 'within tolerance')
        m = sorted(cands, key=err)[0]
        return ModelChoice(m, False, not m.precompiled, 'no model meets the tolerance; most accurate shown')

    # ------------------------------------------------------------- curves
    @property
    def isobars(self) -> list[IsobarInfo]:
        out = []
        for d in (self._data.get('derived') or {}).get('isobars') or []:
            tr = d.get('T_range') or [None, None]
            out.append(IsobarInfo(p=float(d['p']), phase=d['phase'], T_range=tuple(tr), n=int(d.get('n') or 0),
                                  Tsat=d.get('Tsat')))
        return out

    def models_npz(self) -> str | None:
        """File name of ``<id>.models.npz`` (None if the entry has none)."""
        for m in (self._data.get('models') or {}).values():
            if isinstance(m, dict):
                if 'npz' in m:
                    return m['npz']
                for v in m.values():
                    if isinstance(v, dict) and 'npz' in v:
                        return v['npz']
        name = f'{self.id}.models.npz'
        return name if self._base_dir and (self._base_dir / name).is_file() else None

    def isobar(self, p: float, phase: str) -> dict[str, np.ndarray]:
        """Dense isobar arrays ``{'T': ..., 'rho': ..., 'cp': ...}`` (NaN where unavailable)."""
        npz = self.models_npz()
        if not npz:
            raise LibraryDataError(f'{self.id}: no isobars')
        out = {}
        for key in self.npz_keys(npz):
            parts = key.split('/')
            if len(parts) == 4 and parts[0] == 'isobar' and parts[2] == phase:
                try:
                    if math.isclose(float(parts[1]), float(p), rel_tol=1e-9):
                        out[parts[3]] = self.array(npz, key)
                except ValueError:
                    continue
        if not out:
            raise LibraryDataError(f'{self.id}: no isobar at p={p} for phase {phase}')
        return out

    def grid(self) -> dict[str, np.ndarray] | None:
        """The (p, T) [or (x, T), or (p, T, R) humid air] grid arrays, or None."""
        g = self._data.get('grid')
        if not g or not g.get('file'):
            return None
        if self._grid is None:
            path = self._npz_path(g['file'])
            if not path.is_file():
                raise LibraryDataError(f'{self.id}: grid file {g["file"]} not found (Git LFS checkout?)')
            with np.load(path, allow_pickle=False) as z:
                self._grid = {k: np.asarray(z[k]) for k in z.files}
        return dict(self._grid)

    @property
    def grid_info(self) -> dict | None:
        g = self._data.get('grid')
        return copy.deepcopy(g) if g else None

    # ------------------------------------------------------------- user data points
    @property
    def data_points(self) -> dict[str, DataPoints]:
        out = {}
        for name, d in (self._data.get('data_points') or {}).items():
            npz, key = d.get('npz'), d.get('key')
            T = self.array(npz, f'{key}.T')
            y = self.array(npz, f'{key}.y')
            p = d.get('p')
            if d.get('p_array'):
                p = self.array(npz, f'{key}.p')
            out[name] = DataPoints(name=name, property=d.get('property', name), T=T, values=y, p=p,
                                   unit=d.get('unit'), source=d.get('source'), note=d.get('note'))
        return out

    def __repr__(self):
        return f'MaterialEntry({self.id!r}, source={self.source!r}, category={self.category!r})'


# ----------------------------------------------------------------------------- helpers
_KEY_RE = re.compile(r'^[A-Za-z0-9][\w.:+\-]*$')


# Roles whose values are free text (handbook titles, NASA reference codes), not keys.
FREE_TEXT_ROLES = frozenset({'handbook', 'program', 'ref_code', 'species', 'software', 'nist_references_page'})


def _split_refs(value, lookup, role: str | None = None) -> tuple[list[str], list[str]]:
    """(BibTeX keys, free-text notes) of a ``references`` value.

    Values are a key, a list of keys, or ``'K1,K2'`` / ``'K1; K2 (comment)'``.
    A token is a key when it resolves, or when it looks like one (no blanks,
    no URL); a resolvable first word with a trailing comment yields the key and
    keeps the whole token as a note. Everything else is a note.
    """
    if value is None:
        return [], []
    if isinstance(value, (list, tuple)):
        keys, notes = [], []
        for v in value:
            k, n = _split_refs(v, lookup, role)
            keys.extend(k)
            notes.extend(n)
        return keys, notes
    if not isinstance(value, str):
        return [], []
    if role in FREE_TEXT_ROLES:
        if lookup is not None and value.strip() and lookup(value.strip()) is not None:
            return [value.strip()], []
        return [], ([value] if value.strip() else [])
    keys, notes = [], []
    for token in re.split(r'[,;]', value):
        token = token.strip()
        if not token:
            continue
        if '://' in token:
            notes.append(token)
            continue
        if _KEY_RE.match(token) and ' ' not in token:
            keys.append(token)
            continue
        first = token.split()[0]
        if lookup is not None and _KEY_RE.match(first) and lookup(first) is not None:
            keys.append(first)
        notes.append(token)
    return keys, notes


def _fraction_key(fraction: float, derived: dict) -> str:
    for k in derived:
        if k.startswith('x='):
            try:
                if math.isclose(float(k[2:]), float(fraction), rel_tol=1e-9):
                    return k
            except ValueError:
                pass
    return f'x={fraction}'


def _infer_phases(data: dict) -> list[str]:
    if data.get('category') == 'solid':
        return ['solid']
    phases = []
    for key, v in (data.get('models') or {}).items():
        if not isinstance(v, dict):
            continue
        m = _X_PREFIX.match(key)
        rest = m.group(2) if m else key
        prefix = rest.split('.', 1)[0] if '.' in rest else None
        if prefix in FLUID_PHASES and prefix not in phases:
            phases.append(prefix)
    for p in FLUID_PHASES:
        if p in (data.get('derived') or {}) and p not in phases:
            phases.append(p)
    return [p for p in FLUID_PHASES if p in phases] or (['gas'] if data.get('category') == 'species/gas' else [])


# ---- NEW-G3-1 (AB1.C2-FIX round 3 G5, owner 2026-12-07): cited room-temperature E and nu of the primary solids ----
# A shipped solid whose own E / nu are null takes them from the cited sidecar (library/mechanical.py), so the
# browser shows them and the add-to-case path (_scalar_base) stores them; the citation is added to the notes.
# User and classic entries are not touched (classic carries its own cited values in materials.yaml). Appended so no
# cited line moves.
_constants_before_g5 = MaterialEntry.constants
_notes_before_g5 = MaterialEntry.notes


def _g5_mechanical_row(self):
    if self.source != SOURCE_SHIPPED or not self._solid_entry:
        return None
    from .mechanical import room_temperature
    return room_temperature(self.id)


def _g5_constants(self) -> dict:
    out = _constants_before_g5.fget(self)
    row = _g5_mechanical_row(self)
    if row is not None:
        for key in ('E', 'nu'):
            if out.get(key) is None:
                out[key] = row[key]
    return out


def _g5_notes(self) -> list[str]:
    out = _notes_before_g5.fget(self)
    row = _g5_mechanical_row(self)
    if row is not None:
        from .mechanical import citation_note
        out.append(citation_note(row))
    return out


MaterialEntry.constants = property(_g5_constants)
MaterialEntry.notes = property(_g5_notes)
