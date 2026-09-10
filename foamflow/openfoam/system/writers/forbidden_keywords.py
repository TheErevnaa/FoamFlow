import logging
import re

logger = logging.getLogger(__name__)

class ForbiddenKeywordError(RuntimeError):
    """Raised when a NextFOAM-specific keyword is found in v13 output."""
    pass

NEXTFOAM_FORBIDDEN_KEYWORDS = {
    'buoyantSimpleNFoam', 'buoyantPimpleNFoam', 'chtMultiRegionSimpleNFoam',
    'chtMultiRegionPimpleNFoam', 'thermoParcelBuoyantSimpleNFoam',
    'thermoParcelBuoyantPimpleNFoam', 'TSLAeroFoam', 'UTSLAeroFoam',
    'VKLimited', 'backwardDualTime', 'LU-SGS', 'Riemann',
    'solveFlow', 'solveEnergy', 'solveSpecies',
    'scalarSemiImplicitSource', 'scalarFixedValueConstraint', 'explicitPorositySource'
}

NEXTFOAM_FORBIDDEN_IN_APPLICATION = {
    'buoyantSimpleNFoam',
    'buoyantPimpleNFoam',
    'chtMultiRegionSimpleNFoam',
    'chtMultiRegionPimpleNFoam',
    'thermoParcelBuoyantSimpleNFoam',
    'thermoParcelBuoyantPimpleNFoam',
    'TSLAeroFoam',
    'UTSLAeroFoam',
}

def scan_dict_for_forbidden(data, forbidden: set[str], path: str = '') -> list[str]:
    violations = []
    # Dictionary files are not always dict-rooted: vector/scalar field files
    # (e.g. the manualInjection cloudPositions vectorField) carry a top-level
    # list. Handle non-dict roots so validation doesn't crash on them.
    if isinstance(data, (list, tuple)):
        for i, item in enumerate(data):
            if isinstance(item, (dict, list, tuple)):
                violations.extend(scan_dict_for_forbidden(item, forbidden, f'{path}[{i}]'))
            elif isinstance(item, str):
                for kw in forbidden:
                    pattern = rf'(?<![a-zA-Z0-9_]){re.escape(kw)}(?![a-zA-Z0-9_])'
                    if re.search(pattern, item):
                        violations.append(f"Forbidden keyword '{kw}' found in LIST item at '{path}[{i}]'")
        return violations
    if not isinstance(data, dict):
        return violations
    for key, value in data.items():
        current_path = f'{path}/{key}' if path else key
        key_str = str(key)
        for kw in forbidden:
            pattern = rf'(?<![a-zA-Z0-9_]){re.escape(kw)}(?![a-zA-Z0-9_])'
            if re.search(pattern, key_str):
                violations.append(f"Forbidden keyword '{kw}' found in dict KEY at '{current_path}'")
        
        if isinstance(value, dict):
            violations.extend(scan_dict_for_forbidden(value, forbidden, current_path))
        elif isinstance(value, str):
            for kw in forbidden:
                pattern = rf'(?<![a-zA-Z0-9_]){re.escape(kw)}(?![a-zA-Z0-9_])'
                if re.search(pattern, value):
                    violations.append(f"Forbidden keyword '{kw}' found in VALUE '{value}' at '{current_path}'")
        elif isinstance(value, (list, tuple)):
            for i, item in enumerate(value):
                if isinstance(item, str):
                    for kw in forbidden:
                        pattern = rf'(?<![a-zA-Z0-9_]){re.escape(kw)}(?![a-zA-Z0-9_])'
                        if re.search(pattern, item):
                            violations.append(f"Forbidden keyword '{kw}' found in LIST item at '{current_path}[{i}]'")
                elif isinstance(item, dict):
                    violations.extend(scan_dict_for_forbidden(item, forbidden, f'{current_path}[{i}]'))
    return violations

def validate_v13_dict(data: dict, dict_name: str):
    violations = scan_dict_for_forbidden(data, NEXTFOAM_FORBIDDEN_KEYWORDS)
    if violations:
        msg = f"v13 compatibility violations in {dict_name}:\n"
        msg += "\n".join(f"  - {v}" for v in violations)
        logger.error(msg)
        raise ForbiddenKeywordError(msg)
