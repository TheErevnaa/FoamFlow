# -*- coding: utf-8 -*-
from __future__ import annotations

import re
from dataclasses import dataclass, field as dc_field
from typing import Callable, List, Optional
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
    'muTilda': 'volScalarField',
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

        try:
            self.spec = CaseSpec.from_db()
            self.adapter = get_adapter(self.spec.physics_family)
            self.active_resolver = ActiveFieldResolver(self.adapter, self.spec)
            active_fields = self.active_resolver.resolve(region)
            self.active_names = {f.canonical_name for f in active_fields}
            self.active_bases = {f.base_name for f in active_fields}
        except Exception:
            self.active_names = set()
            self.active_bases = set()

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

def make_field_resolver(region: str) -> FieldResolver:
    return FieldResolver(region)

def validate(text: str, field_resolver: Callable[[str], FType | None], dimensions_str: str) -> ValidationResult:
    result = ValidationResult(ok=True)

    # 1. Validate dimensions
    if not validate_dimensions(dimensions_str):
        result.errors.append("Dimension string must be 7 integers enclosed in square brackets.")
        result.ok = False

    # 2. Parse expression
    try:
        node = parse(text)
    except ExpressionSyntaxError as e:
        result.errors.append(str(e))
        result.ok = False
        return result

    # 3. Collect referenced fields
    referenced_fields = []
    def collect_fields(n: ASTNode):
        if isinstance(n, FieldRef):
            if n.name != 'pi' and n.name not in referenced_fields:
                referenced_fields.append(n.name)
        elif isinstance(n, BinOp):
            collect_fields(n.left)
            collect_fields(n.right)
        elif isinstance(n, UnaryOp):
            collect_fields(n.operand)
        elif isinstance(n, Component):
            collect_fields(n.field)
        elif isinstance(n, Call):
            for arg in n.args:
                collect_fields(arg)
    collect_fields(node)
    result.referenced_fields = referenced_fields

    # 4. Type check
    try:
        res_type = check_type(node, field_resolver)
        result.result_type = res_type
    except ExpressionTypeError as e:
        result.errors.append(str(e))
        result.ok = False
        return result

    # 5. Check active status (if resolver has is_active method)
    is_active_check = getattr(field_resolver, 'is_active', None)
    if is_active_check:
        for field in referenced_fields:
            if not is_active_check(field):
                result.warnings.append(f"Field '{field}' exists in manifest but is not active for the current models.")

    return result
