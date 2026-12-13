# -*- coding: utf-8 -*-
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field as dc_field
from typing import Callable, List, Optional
from foamflow.base.field_files import fieldPath, readHead
from .ast_model import ASTNode, FieldRef, BinOp, UnaryOp, Component, Call, FType
from .parser import parse
from .type_checker import check_type
from . import ExpressionSyntaxError, ExpressionTypeError

@dataclass
class ValidationResult:
    ok: bool
    errors: List[str] = dc_field(default_factory=list)
    warnings: List[str] = dc_field(default_factory=list)
    result_type: Optional[FType] = None
    referenced_fields: List[str] = dc_field(default_factory=list)
    inferred_dimensions: object = None
    ast: object = None
    symbol_table: object = None
    error_objects: list = dc_field(default_factory=list)

def validate_dimensions(dim_str: str) -> bool:
    match = re.match(r'^\s*\[\s*(-?\d+)\s+(-?\d+)\s+(-?\d+)\s+(-?\d+)\s+(-?\d+)\s+(-?\d+)\s+(-?\d+)\s*\]\s*$', dim_str)
    return match is not None

_STANDARD_FIELDS_DATACLASS = {
    'p': 'volScalarField',
    'p_rgh': 'volScalarField',
    'ph_rgh': 'volScalarField',
    'T': 'volScalarField',
    'U': 'volVectorField',
    'k': 'volScalarField',
    'epsilon': 'volScalarField',
    'omega': 'volScalarField',
    'nut': 'volScalarField',
    'nuTilda': 'volScalarField',
    'alphat': 'volScalarField',
    'rho': 'volScalarField',
    'phi': 'surfaceScalarField',
}

class FieldResolver:
    def __init__(self, region: str) -> None:
        self.region = region
        # Lazy imports of OpenFOAM GUI components
        from foamflow.openfoam.v13.case_spec import CaseSpec
        from foamflow.openfoam.v13.adapters import get_adapter
        from foamflow.openfoam.v13.active_field_resolver import ActiveFieldResolver
        from foamflow.coredb.coredb import CoreDB
        from foamflow.coredb.material_db import MaterialDB
        from foamflow.coredb.region_db import RegionDB

        self.spec = None
        self.adapter = None
        try:
            self.spec = CaseSpec.from_db()
            self.adapter = get_adapter(self.spec.physics_family)
            self.active_resolver = ActiveFieldResolver(self.adapter, self.spec)
            # STB-09: resolve_strict raises on an adapter error, so a failure
            # reads as 'unknown' below instead of 'every field inactive'.
            active_fields = self.active_resolver.resolve_strict(region)
            self.active_names = {f.canonical_name for f in active_fields}
            self.active_bases = {f.base_name for f in active_fields}
            self.active_known = True
        except Exception:
            logging.getLogger(__name__).debug(
                'active fields of region %r unknown', region, exc_info=True)
            self.active_names = set()
            self.active_bases = set()
            self.active_known = False   # no case model: liveness is unknown, not 'inactive'

        # Gather active species in this region
        try:
            primary_material = RegionDB.getMaterial(region)
            species_dict = MaterialDB.getSpecies(primary_material) if primary_material else {}
            self.active_species = set(species_dict.values())
        except Exception:
            self.active_species = set()

        # Gather user defined scalars in this region
        try:
            user_scalars = CoreDB().getUserDefinedScalarsInRegion(region)
            self.user_scalars = {s[1] for s in user_scalars}
        except Exception:
            self.user_scalars = set()

    def __call__(self, name: str) -> FType | None:
        from foamflow.openfoam.v13.field_manifest import get_field_spec
        base = name.split('.', 1)[0] if '.' in name else name

        # Helper to check if a name or its base is known in manifest
        spec = get_field_spec(name) or get_field_spec(base)
        data_class = None
        if spec:
            data_class = spec.data_class
        elif base in _STANDARD_FIELDS_DATACLASS:
            data_class = _STANDARD_FIELDS_DATACLASS[base]

        if data_class:
            if data_class == 'volScalarField':
                return FType.SCALAR
            elif data_class == 'volVectorField':
                return FType.VECTOR
            else:
                return None

        if name in self.active_species or base in self.active_species:
            return FType.SCALAR

        if name in self.user_scalars:
            return FType.SCALAR

        return None

    def is_active(self, name: str) -> bool:
        base = name.split('.', 1)[0] if '.' in name else name
        return (name in self.active_names) or (base in self.active_bases) or (name in self.active_species) or (name in self.user_scalars)

    def active_state(self, name: str):
        """True/False when the case model answers; None when it could not be built."""
        if not getattr(self, 'active_known', True):
            return None
        return self.is_active(name)

    def dims_of(self, name: str):
        """Dimensions of field ``name`` (E7): header > solver adapter > tables > manifest."""
        return field_dimensions(name, spec=self.spec, adapter=self.adapter,
                                species=self.active_species, user_scalars=self.user_scalars,
                                header=getattr(self, 'header_dims', None))


# Standard field dimensions in OpenFOAM v13 (openfoam/boundary_conditions/*.DIMENSIONS).
_STANDARD_DIMS = {
    'U': '[0 1 -1 0 0 0 0]',
    'T': '[0 0 0 1 0 0 0]',
    'k': '[0 2 -2 0 0 0 0]',
    'epsilon': '[0 2 -3 0 0 0 0]',
    'omega': '[0 0 -1 0 0 0 0]',
    'nut': '[0 2 -1 0 0 0 0]',
    'nuTilda': '[0 2 -1 0 0 0 0]',
    'rho': '[1 -3 0 0 0 0 0]',
    'alpha': '[0 0 0 0 0 0 0]',
}
_PRESSURES = ('p', 'p_rgh', 'ph_rgh')
_KINEMATIC_MODULES = ('incompressibleFluid', 'incompressibleDenseParticleFluid')


def _pressure_dims(name, spec, adapter):
    """Physical [1 -1 -2] or kinematic [0 2 -2] pressure for the case's solver (E7)."""
    from .dimensions import Dimensions
    if spec is None:
        return None
    if adapter is not None:
        try:
            d = Dimensions.try_parse(adapter.pressure_dimensions(spec, name))
            if d is not None:
                return d
        except Exception:  # noqa: BLE001 -- fall back to the module rule
            logging.getLogger(__name__).debug('adapter pressure dimensions failed for %s', name, exc_info=True)
    module = getattr(spec, 'solver_module', None)
    family = getattr(spec, 'physics_family', None)
    kinematic = (module in _KINEMATIC_MODULES) if isinstance(module, str) else (
        family == 'incompressible_single_phase')
    return Dimensions.parse('[0 2 -2 0 0 0 0]' if kinematic else '[1 -1 -2 0 0 0 0]')


def field_dimensions(name, *, spec=None, adapter=None, species=(), user_scalars=(), header=None):
    """Dimensions of a case field, or None when no source knows them."""
    from .dimensions import Dimensions
    from foamflow.openfoam.v13.field_manifest import get_field_spec
    if header is not None:
        try:
            d = header(name)
            if d is not None:
                return d
        except Exception:  # noqa: BLE001 -- fall back to the manifest/tables
            logging.getLogger(__name__).debug('field header dimensions failed for %s', name, exc_info=True)
    base = name.split('.', 1)[0] if '.' in name else name
    if base in _PRESSURES:
        return _pressure_dims(base, spec, adapter)
    if base == 'alphat':
        compressible = getattr(spec, 'compressible', None)
        if isinstance(compressible, bool):
            return Dimensions.parse('[1 -1 -1 0 0 0 0]' if compressible else '[0 2 -1 0 0 0 0]')
        return None
    if base in _STANDARD_DIMS:
        return Dimensions.parse(_STANDARD_DIMS[base])
    fspec = get_field_spec(name) or get_field_spec(base)
    if fspec is not None:
        return Dimensions.try_parse(fspec.dimensions)
    if name in species or base in species or name in user_scalars:
        return Dimensions()          # mass fractions and FoamFlow UDS fields are dimensionless
    return None


def read_header_dims(path):
    """``dimensions [..];`` from an OpenFOAM field file header, or None."""
    from .dimensions import Dimensions
    try:
        head = readHead(path, 8192).decode('latin-1')   # FF-0809: a .gz header too
    except (OSError, EOFError):
        return None
    m = re.search(r'^\s*dimensions\s+(\[[^\]]*\])\s*;', head, re.M)
    return Dimensions.try_parse(m.group(1)) if m else None


def make_field_resolver(region: str) -> FieldResolver:
    return FieldResolver(region)


def validate(text: str, field_resolver: Callable[[str], FType | None], dimensions_str: str, *,
             expr_id=None, name: str | None = None, region: str | None = None,
             allow_constant: bool = False) -> ValidationResult:
    """Validate an expression for every caller (dialog, config check, codegen).

    Beyond syntax and types this resolves saved expressions and user functions
    through the region symbol table (E2), checks dependencies and cycles (E3,
    E4), infers dimensions against the declaration (E7) when a dims source
    exists, and refuses inactive fields, also when reached through a saved
    expression (E8).  ``expr_id``/``name`` identify the expression being
    edited so it cannot reference itself.
    """
    from .dimensions import Dimensions, infer_dims
    from .symbols import (SymbolTable, build_symbol_table, referenced_names, called_functions,
                          build_dependency_graph, inline_calls)
    from .errors import DimensionError, CycleError, InactiveFieldError, DependencyError
    from . import ExpressionError
    result = ValidationResult(ok=True)

    def fail(err):
        result.errors.append(str(err))
        result.error_objects.append(err)
        result.ok = False

    # 1. Validate dimensions
    if not validate_dimensions(dimensions_str):
        fail("Dimension string must be 7 integers enclosed in square brackets.")

    # 2. Symbol table: the product resolver sees saved expressions + functions;
    #    a bare resolver (tests, other callers) sees only what it resolves.
    product = isinstance(field_resolver, FieldResolver)
    if isinstance(field_resolver, SymbolTable):
        table = field_resolver
    else:
        rname = region if region is not None else getattr(field_resolver, 'region', '')
        try:
            table = build_symbol_table(rname or '', field_resolver=field_resolver,
                                       exclude_ids=[expr_id] if expr_id else (),
                                       load_saved=product,
                                       expressions=None if product else [],
                                       functions=None if product else [])
        except Exception:  # noqa: BLE001 -- table construction must not hide syntax errors
            table = SymbolTable(region=rname or '', field_resolver=field_resolver,
                                dims_resolver=getattr(field_resolver, 'dims_of', None))
    result.symbol_table = table

    # 3. Parse expression
    try:
        node = parse(text, table)
    except ExpressionSyntaxError as e:
        fail(e)
        return result
    result.ast = node

    # 4. Referenced names (direct) and dependencies
    referenced_fields = referenced_names(node)
    result.referenced_fields = referenced_fields
    if name and (name in referenced_fields or name in called_functions(node)):
        fail(CycleError([name, name]))
        return result
    for n in referenced_fields:
        sym = table.lookup(n)
        if sym is None and n in table.expression_regions:
            fail(DependencyError(f"expression '{n}' belongs to region "
                                 f"'{table.expression_regions[n]}', not '{table.region}'"))
            return result
        if sym is not None and sym.kind == 'expression' and n in table.errors:
            fail(DependencyError(f"expression '{n}' is invalid: {table.errors[n]}"))
            return result
    if expr_id is not None:
        deps = {str(table.lookup(n).id) for n in referenced_fields
                if table.lookup(n) is not None and table.lookup(n).kind == 'expression'}
        saved = []
        if deps and product:
            try:
                from foamflow.base.expression.expression import ExpressionManager
                saved = ExpressionManager.getExpressions()
            except Exception:  # noqa: BLE001
                saved = []
        if saved:
            graph = build_dependency_graph(saved, list(table.functions.values()))
            if str(expr_id) in graph.closure(deps):
                path = [graph.nodes.get(i, ('', i))[1] for i in sorted(deps)]
                fail(CycleError([name or str(expr_id)] + path + [name or str(expr_id)]))
                return result

    # 5. Type check (user functions are checked at their call sites)
    try:
        res_type = check_type(node, table, allow_constant=allow_constant)
        result.result_type = res_type
        inline_calls(node, table.functions)
    except ExpressionError as e:
        fail(e)
        return result

    # 6. Dimensions (only where a dims source exists)
    declared = Dimensions.try_parse(dimensions_str)
    if table.dims_known:
        try:
            inferred = infer_dims(node, table)
        except ExpressionError as e:
            fail(e)
            return result
        result.inferred_dimensions = inferred
        if inferred is None:
            result.warnings.append('Dimensions could not be verified: a referenced field has unknown dimensions.')
        elif declared is not None and inferred != declared:
            fail(DimensionError(f'expression has dimensions {inferred}, declared {declared}',
                                (node.col_offset, node.end_col_offset), expected=declared, got=inferred))
            return result

    # 7. Inactive fields refuse (E8), also through saved expressions
    for fld, via in transitive_fields(node, table):
        if table.is_active(fld) is False:
            fail(InactiveFieldError(fld, 'it exists in the manifest but is not active for the current models',
                                    via=via))
    return result


def transitive_fields(node, table, _via=None, _seen=None):
    """(field name, via expression) for every case field reached from ``node``."""
    from .symbols import referenced_names, inline_calls
    seen = _seen if _seen is not None else set()
    try:
        node = inline_calls(node, table.functions)
    except Exception:  # noqa: BLE001 -- an un-inlinable call: walk the node as written
        logging.getLogger(__name__).debug('inline_calls failed in transitive_fields', exc_info=True)
    out = []
    for n in referenced_names(node):
        sym = table.lookup(n)
        if sym is None or n in seen:
            continue
        seen.add(n)
        if sym.kind == 'expression':
            try:
                sub = parse(table.expression_texts.get(n, ''), table)
            except Exception:  # noqa: BLE001
                continue
            out.extend(transitive_fields(sub, table, _via or n, seen))
        elif sym.kind == 'field':
            out.append((n, _via))
    return out


# W4 P-RMEX-10: an active phase fraction ``alpha.<phase>`` resolves to a scalar.
# The manifest has no ``alpha`` entry and _STANDARD_FIELDS_DATACLASS omits it, so
# the resolver answered None ("unknown identifier") for a field ActiveFieldResolver
# lists as written to 0/.  Phase fractions are volScalarFields in every v13 solver.
_PHASE_FRACTION_BASES = frozenset({'alpha'})
_FieldResolverCallBase = FieldResolver.__call__


def _fieldResolverCall(self, name):
    found = _FieldResolverCallBase(self, name)
    if found is not None:
        return found
    base = name.split('.', 1)[0]
    if base in _PHASE_FRACTION_BASES and name in getattr(self, 'active_names', ()):
        return FType.SCALAR
    return None


FieldResolver.__call__ = _fieldResolverCall



# ------------------------------------------------------------------ P-RMEX-15 (A4 finding)
# ActiveFieldResolver lists the fields written to 0/ (solver inputs).  A
# compressible fluid solver also constructs and writes the density ``rho`` at
# every write time (v13 fluid/multiRegion fluid: rho_ READ_IF_PRESENT,
# AUTO_WRITE), but rho is no input, so ``p/rho`` or ``rho*U`` was refused as
# "not active for the current models" on a compressible case whose time
# directories carry rho (measured on CAR-CMP-DUCT and CAR-W4-MR-SPHERE/fluid).
# rho is active when the flow is compressible and the region is not a solid.
def _solverRegistersRho(resolver) -> bool:
    if getattr(resolver.spec, 'compressible', None) is not True:
        return False
    try:
        from foamflow.coredb.material_db import Phase
        from foamflow.coredb.region_db import RegionDB
        return RegionDB.getPhase(resolver.region) != Phase.SOLID
    except Exception:  # noqa: BLE001 -- no region material: a single fluid region
        return True


_FieldResolverIsActiveBase = FieldResolver.is_active


def _fieldResolverIsActive(self, name: str) -> bool:
    if _FieldResolverIsActiveBase(self, name):
        return True
    return name == 'rho' and _solverRegistersRho(self)


FieldResolver.is_active = _fieldResolverIsActive


# ------------------------------------------------------------------ A4 finding P-RMEX-19 (UDS dims)
# A FoamFlow user-defined scalar is written dimensionless (0/<name> `dimensions
# [0 0 0 0 0 0 0]`), but field_dimensions consulted the standard-name table
# first, so a UDS named like a standard field (the frozen-flow tracer `T` of
# Test 5) was validated as a temperature; `T*2` declared [K] and v13 aborted
# ("Different dimensions for = [temperature] = []", CAR-W4-UDS-PITZ).  A name
# that is a user scalar of the region is dimensionless before any table.
_FieldResolverDimsOfBase = FieldResolver.dims_of


def _fieldResolverDimsOf(self, name: str):
    if getattr(self, 'header_dims', None) is None and name in getattr(self, 'user_scalars', ()):
        from .dimensions import Dimensions
        return Dimensions()
    return _FieldResolverDimsOfBase(self, name)


FieldResolver.dims_of = _fieldResolverDimsOf


# ------------------------------------------------------------------ W4 E7 "selected-context field dimensions"
# FieldResolver.dims_of documented "header > solver adapter > tables >
# manifest" but nothing set header_dims, so a written case's own field headers
# were never consulted: a field whose file says otherwise than the tables (a
# UDS named T, a kinematic p on a solver the adapter thinks physical, ...) was
# validated with the wrong dimensions and v13 aborted at run time.  When the
# selected case has the field written, its `dimensions` header for that
# region/time decides; the tables/manifest are only the fallback.
def _selectedCaseRoot():
    try:
        from foamflow.services.results.results_service import ResultsService
        root = ResultsService._currentRoot()
    except Exception:  # noqa: BLE001 -- no case open
        return None
    if root is None:
        return None
    from pathlib import Path
    root = Path(root)
    return root if (root / 'system').is_dir() else None


def _timeDirs(base):
    out = []
    try:
        for p in base.iterdir():
            if p.is_dir():
                try:
                    out.append((float(p.name), p))
                except ValueError:
                    pass
    except OSError:
        return []
    return [p for _, p in sorted(out, key=lambda x: x[0], reverse=True)]


def _fieldHeaderFile(root, region: str, name: str, time='latest'):
    """The field file of ``name`` at the selected time (latest written time that has it), or None."""
    bases = [root, root / 'processor0']
    for base in bases:
        if not base.is_dir():
            continue
        if time not in (None, 'latest'):
            dirs = [d for d in _timeDirs(base) if abs(float(d.name) - float(time)) <= 1e-12 * max(1.0, abs(float(time)))]
        else:
            dirs = _timeDirs(base)
        for d in dirs:
            f = fieldPath((d / region) if region else d, name)   # FF-0809: name or name.gz
            if f is not None:
                return f
    return None


def _fieldResolverHeaderDims(self, name: str):
    """Dimensions from the selected case's field header (region/time), or None when no file exists."""
    cache = self.__dict__.setdefault('_headerDimsCache', {})
    if name in cache:
        return cache[name]
    d = None
    root = _selectedCaseRoot()
    if root is not None:
        f = _fieldHeaderFile(root, self.region or '', name, getattr(self, 'time', 'latest'))
        if f is not None:
            d = _readHeaderDims(f)
    cache[name] = d
    return d


def _readHeaderDims(path):
    """read_header_dims, plus v13's dimensionless spelling `dimensions [];`."""
    d = read_header_dims(path)
    if d is not None:
        return d
    try:
        head = readHead(path, 8192).decode('latin-1')   # FF-0809
    except (OSError, EOFError):
        return None
    if re.search(r'^\s*dimensions\s+\[\s*\]\s*;', head, re.M):
        from .dimensions import Dimensions
        return Dimensions()
    return None


FieldResolver.header_dims = _fieldResolverHeaderDims
FieldResolver.time = 'latest'


def _fieldResolverDimsOfSelected(self, name: str):  # header > UDS (P-RMEX-19) > tables/manifest
    d = self.header_dims(name)
    if d is not None:
        return d
    if name in getattr(self, 'user_scalars', ()):
        from .dimensions import Dimensions
        return Dimensions()
    return field_dimensions(name, spec=self.spec, adapter=self.adapter, species=self.active_species,
                            user_scalars=self.user_scalars, header=None)


FieldResolver.dims_of = _fieldResolverDimsOfSelected


# W4 MON-EXPR P-RMEX-20: phase-qualified species (<specie>.<phase>).  The resolver
# gathered species from the region's PRIMARY material only, so a multiphase region
# whose species live on a secondary phase (bubbleColumnEvaporating: air/H2O in the
# gas phase) answered "unknown identifier: H2O.gas" although ActiveFieldResolver
# lists H2O.gas as a written field.  Every phase material of the region contributes
# its species under the name the case writer emits (adapters/multiphase_euler.py):
# f"{specie}.{MaterialDB.getOpenfoamName(mid)}".
def _phaseQualifiedSpecies(region):
    from foamflow.coredb.material_db import MaterialDB
    from foamflow.coredb.region_db import RegionDB
    try:
        primary = RegionDB.getMaterial(region)
        secondaries = RegionDB.getSecondaryMaterials(region)
    except Exception:
        return set()
    if not primary or not secondaries:
        return set()
    names = set()
    for mid in [primary] + list(secondaries):
        try:
            phase = MaterialDB.getOpenfoamName(mid)
            names |= {f'{s}.{phase}' for s in MaterialDB.getSpecies(mid).values()}
        except Exception:
            continue
    return names


_fieldResolverInitPrimaryOnly = FieldResolver.__init__


def _fieldResolverInitWithPhases(self, region):
    _fieldResolverInitPrimaryOnly(self, region)
    self.active_species = set(self.active_species) | _phaseQualifiedSpecies(region)


FieldResolver.__init__ = _fieldResolverInitWithPhases
