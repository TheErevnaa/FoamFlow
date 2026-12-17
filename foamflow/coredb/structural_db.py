#!/usr/bin/env python
# -*- coding: utf-8 -*-

from enum import Enum
from foamflow.coredb import coredb


class SolidAnalysisType(Enum):
    THERMAL = 'thermal'         # CHT — existing
    STRUCTURAL = 'structural'   # solidDisplacement — NEW


class StructuralDB(object):
    XPATH = '/models/structuralModels'

    @classmethod
    def getSolidAnalysisType(cls) -> SolidAnalysisType:
        val = coredb.CoreDB().getValue(cls.XPATH + '/analysisType')
        try:
            return SolidAnalysisType(val)
        except ValueError:
            return SolidAnalysisType.THERMAL

    @classmethod
    def isStructuralAnalysis(cls) -> bool:
        return cls.getSolidAnalysisType() == SolidAnalysisType.STRUCTURAL

    @classmethod
    def isThermalStressEnabled(cls) -> bool:
        val = coredb.CoreDB().getValue(cls.XPATH + '/thermalStress')
        return val in ('yes', 'true')

    @classmethod
    def isPlaneStress(cls) -> bool:
        val = coredb.CoreDB().getValue(cls.XPATH + '/planeStress')
        return val in ('yes', 'true')


# ---- FF-0769: structural solid regions of a multi-region case ---------------------------------------------------
# A solid region of a multi-region case may run solidDisplacement (foamMultiRun loads a module per region,
# regionSolvers.C:118,154-155). Its settings live in /regions/region[name=R]/structural (absent = plain solid).
# The case block /models/structuralModels and /numericalConditions/structuralSolid stay the single-region store and
# seed a region's element when it is first made structural (no value is invented: v13 reads thermalStress,
# planeStress and compactNormalStress with lookup and no default, solidDisplacementThermo.C:45-46,
# solidDisplacement.C:60). Appended so no register-cited line moves.

_NUMERICS_XPATH = '/numericalConditions/structuralSolid'
#: The leaves of numerics; the first four are always written, the switches only when not 'default'.
NUMERIC_LEAVES = ('compactNormalStress', 'correctors', 'correctorTolerance', 'accelerationFactor')
SWITCH_LEAVES = ('flow', 'models', 'thermophysics')
#: The schema defaults of /numericalConditions/structuralSolid, used only when that block is absent.
_SCHEMA_NUMERICS = {'compactNormalStress': 'true', 'correctors': '1', 'correctorTolerance': '0',
                    'accelerationFactor': '1'}


def _sdb(db=None):
    return db if db is not None else coredb.CoreDB()


def _truthy(value) -> bool:
    return str(value).strip().lower() in ('yes', 'true')


def _bool_text(value) -> str:
    if isinstance(value, str):
        return 'true' if _truthy(value) else 'false'
    return 'true' if value else 'false'


def _value(db, xpath, fallback=None):
    try:
        if db.exists(xpath):
            return db.getValue(xpath)
    except (LookupError, ValueError):
        pass
    return fallback


def _is_multi_region(db) -> bool:
    try:
        return len(db.getRegions()) > 1
    except (LookupError, AttributeError):
        return False


def _regionXPath(rname) -> str:
    from foamflow.coredb.region_db import RegionDB
    return RegionDB.getXPath(rname) + '/structural'


def _caseThermalStress(db) -> bool:
    return _truthy(_value(db, StructuralDB.XPATH + '/thermalStress', 'false'))


def _casePlaneStress(db) -> bool:
    return _truthy(_value(db, StructuralDB.XPATH + '/planeStress', 'false'))


def _seedNumerics(db) -> dict:
    return {k: str(_value(db, f'{_NUMERICS_XPATH}/{k}', v)) for k, v in _SCHEMA_NUMERICS.items()}


def _hasRegionElement(rname, db) -> bool:
    return db.exists(_regionXPath(rname) + '/analysisType')


def _isStructuralRegion(rname, db=None) -> bool:
    """Multi-region: a solid region whose element says structural. Single region: the case value."""
    db = _sdb(db)
    if not _is_multi_region(db):
        return StructuralDB.isStructuralAnalysis()
    from foamflow.coredb.region_solver_rule import ROLE_SOLID, region_role
    if region_role(rname, db) != ROLE_SOLID:
        return False
    return _value(db, _regionXPath(rname) + '/analysisType') == SolidAnalysisType.STRUCTURAL.value


def _regionBool(rname, leaf, db, case_reader):
    if rname is None or not _is_multi_region(db):
        return case_reader(db)
    xpath = _regionXPath(rname) + '/' + leaf
    if db.exists(xpath):
        return _truthy(db.getValue(xpath))
    return case_reader(db)


def _isThermalStressEnabled(cls, rname=None, db=None) -> bool:
    """None or a single-region case: the case block (as before FF-0769); a region of a multi-region case: its own."""
    return _regionBool(rname, 'thermalStress', _sdb(db), _caseThermalStress)


def _isPlaneStress(cls, rname=None, db=None) -> bool:
    return _regionBool(rname, 'planeStress', _sdb(db), _casePlaneStress)


def _structuralRegions(db=None) -> list:
    db = _sdb(db)
    if not _is_multi_region(db):
        return []
    return [r for r in db.getRegions() if _isStructuralRegion(r, db)]


def _regionNumerics(rname, db=None) -> dict:
    """The region's numerics; the seed values when the region has no element yet. Switches are None when absent
    or 'default' (the v13 default, true)."""
    db = _sdb(db)
    base = _regionXPath(rname) + '/numerics'
    seed = _seedNumerics(db)
    out = {}
    for leaf in NUMERIC_LEAVES:
        out[leaf] = str(_value(db, f'{base}/{leaf}', seed[leaf]))
    for leaf in SWITCH_LEAVES:
        v = _value(db, f'{base}/{leaf}')
        out[leaf] = v if v in ('yes', 'no') else None
    return out


def _regionStructural(rname, db=None) -> dict:
    db = _sdb(db)
    has = _hasRegionElement(rname, db)
    xp = _regionXPath(rname)
    return {
        'analysis_type': _value(db, xp + '/analysisType') if has else SolidAnalysisType.THERMAL.value,
        'thermal_stress': _truthy(_value(db, xp + '/thermalStress')) if has else _caseThermalStress(db),
        'plane_stress': _truthy(_value(db, xp + '/planeStress')) if has else _casePlaneStress(db),
        'numerics': _regionNumerics(rname, db),
        'seeded_from_case': not has,
    }


def _elementText(analysis_type, thermal_stress, plane_stress, numerics) -> str:
    leaves = ''.join(f'<{k}>{numerics[k]}</{k}>' for k in NUMERIC_LEAVES)
    leaves += ''.join(f'<{k}>{numerics[k]}</{k}>' for k in SWITCH_LEAVES if numerics.get(k) in ('yes', 'no'))
    return (f'<structural xmlns="https://foamflow.org"><analysisType>{analysis_type}</analysisType>'
            f'<thermalStress>{_bool_text(thermal_stress)}</thermalStress>'
            f'<planeStress>{_bool_text(plane_stress)}</planeStress><numerics>{leaves}</numerics></structural>')


def _setRegionStructural(db, rname, analysis_type, thermal_stress=None, plane_stress=None):
    """Write the region's analysis type (call inside a CoreDB transaction). The first write creates the element
    seeded from the single-region store; thermal keeps the element so a later toggle restores the values."""
    analysis_type = analysis_type.value if isinstance(analysis_type, SolidAnalysisType) else str(analysis_type)
    SolidAnalysisType(analysis_type)  # ValueError for anything else
    xp = _regionXPath(rname)
    if not _hasRegionElement(rname, db):
        from foamflow.coredb.region_db import RegionDB
        ts = _caseThermalStress(db) if thermal_stress is None else thermal_stress
        ps = _casePlaneStress(db) if plane_stress is None else plane_stress
        numerics = dict(_seedNumerics(db), flow=None, models=None, thermophysics=None)
        db.addElementFromString(RegionDB.getXPath(rname), _elementText(analysis_type, ts, ps, numerics))
        return
    db.setValue(xp + '/analysisType', analysis_type)
    if thermal_stress is not None:
        db.setValue(xp + '/thermalStress', _bool_text(thermal_stress))
    if plane_stress is not None:
        db.setValue(xp + '/planeStress', _bool_text(plane_stress))


def _setRegionNumerics(db, rname, **values):
    """Write numerics leaves (inside a transaction). A switch set to None or 'default' is removed."""
    unknown = set(values) - set(NUMERIC_LEAVES) - set(SWITCH_LEAVES)
    if unknown:
        raise KeyError(', '.join(sorted(unknown)))
    if not _hasRegionElement(rname, db):
        raise LookupError(_regionXPath(rname))
    base = _regionXPath(rname) + '/numerics'
    for leaf in NUMERIC_LEAVES:
        if leaf in values and values[leaf] is not None:
            v = values[leaf]
            db.setValue(f'{base}/{leaf}', _bool_text(v) if leaf == 'compactNormalStress' else str(v))
    for leaf in SWITCH_LEAVES:
        if leaf not in values:
            continue
        v = values[leaf]
        if isinstance(v, bool):
            v = 'yes' if v else 'no'
        xpath = f'{base}/{leaf}'
        if v in (None, 'default'):
            if db.exists(xpath):
                db.removeElement(xpath)
        elif db.exists(xpath):
            db.setValue(xpath, v)
        else:
            db.addElementFromString(base, f'<{leaf} xmlns="https://foamflow.org">{v}</{leaf}>')


def _numericsValue(rname, leaf, db=None):
    """The writer's read: the region block for a structural region of a multi-region case, the single-region
    block /numericalConditions/structuralSolid otherwise (unchanged single-region path)."""
    db = _sdb(db)
    if rname is not None and _is_multi_region(db) and _hasRegionElement(rname, db):
        if leaf in SWITCH_LEAVES:
            return _regionNumerics(rname, db)[leaf]
        return _value(db, _regionXPath(rname) + '/numerics/' + leaf)
    return _value(db, f'{_NUMERICS_XPATH}/{leaf}', _SCHEMA_NUMERICS.get(leaf))


StructuralDB.regionXPath = classmethod(lambda cls, rname: _regionXPath(rname))
StructuralDB.regionNumericsXPath = classmethod(lambda cls, rname: _regionXPath(rname) + '/numerics')
StructuralDB.isStructuralRegion = classmethod(lambda cls, rname, db=None: _isStructuralRegion(rname, db))
StructuralDB.isThermalStressEnabled = classmethod(_isThermalStressEnabled)
StructuralDB.isPlaneStress = classmethod(_isPlaneStress)
StructuralDB.structuralRegions = classmethod(lambda cls, db=None: _structuralRegions(db))
StructuralDB.regionStructural = classmethod(lambda cls, rname, db=None: _regionStructural(rname, db))
StructuralDB.setRegionStructural = classmethod(
    lambda cls, db, rname, analysis_type, thermal_stress=None, plane_stress=None:
    _setRegionStructural(db, rname, analysis_type, thermal_stress, plane_stress))
StructuralDB.regionNumerics = classmethod(lambda cls, rname, db=None: _regionNumerics(rname, db))
StructuralDB.setRegionNumerics = classmethod(lambda cls, db, rname, **values: _setRegionNumerics(db, rname, **values))
StructuralDB.numericsValue = classmethod(lambda cls, rname, leaf, db=None: _numericsValue(rname, leaf, db))


# ---- FF-0769 (restored 12-04, amendment 6): hydrostaticDisplacement on a structural boundary --------------------
# hydrostaticDisplacement (applications/modules/solidDisplacement/derivedFvPatchFields/hydrostaticDisplacement)
# looks up the registered "g" (C:89-90). The solid modules never register it; the buoyancyForce fvModel does
# (buoyancyForce.C:76-86, MUST_READ constant/g) and adds no term to D (addSupFields() is U only). Probed 12-04 on
# plateHole (foamRun) and beside a fluid (foamMultiRun): rc 0, D differs from a traction-only run. A plain wall states
# it in structural/constraint, a coupled boundary in structural/coupledConstraint; the three leaves are MUST_READ
# (C:41-46) and have no default. g comes from the case's operating-conditions gravity, never a FoamFlow value.
HYDROSTATIC = 'hydrostatic'
HYDROSTATIC_LEAVES = ('rhoLiquid', 'liquidSurfacePressure', 'liquidSurfacePoint')


def _isCoupledStructuralBoundary(db, xpath, bctype) -> bool:
    """A thermo-coupled wall or a region interface: the boundaries that read structural/coupledConstraint."""
    from foamflow.coredb.boundary_db import BoundaryType, InterfaceMode
    if bctype == BoundaryType.THERMO_COUPLED_WALL.value:
        return True
    if bctype == BoundaryType.INTERFACE.value:
        mode = xpath + '/interface/mode'
        return db.exists(mode) and db.getValue(mode) == InterfaceMode.REGION_INTERFACE.value
    return False


def _structuralConstraintLeaf(db, xpath, bctype):
    """The leaf the D writer reads for this boundary, or None when it reads none (symmetry, empty, patch...)."""
    from foamflow.coredb.boundary_db import BoundaryType
    if _isCoupledStructuralBoundary(db, xpath, bctype):
        return xpath + '/structural/coupledConstraint'
    if bctype == BoundaryType.WALL.value:
        return xpath + '/structural/constraint'
    return None


def _hydrostaticBoundaries(rname, db=None) -> list:
    """[(bcid, name)] of the region's boundaries whose constraint is hydrostatic."""
    from foamflow.coredb.boundary_db import BoundaryDB
    db = _sdb(db)
    out = []
    for bcid, name, bctype in db.getBoundaryConditions(rname):
        leaf = _structuralConstraintLeaf(db, BoundaryDB.getXPath(bcid), bctype)
        if leaf is not None and _value(db, leaf) == HYDROSTATIC:
            out.append((bcid, name))
    return out


def _hydrostaticMissingLeaves(bcid, db=None) -> list:
    from foamflow.coredb.boundary_db import BoundaryDB
    db = _sdb(db)
    xp = BoundaryDB.getXPath(bcid) + '/structural/'
    return [leaf for leaf in HYDROSTATIC_LEAVES if not _hydrostaticLeafOk(leaf, _value(db, xp + leaf, ''))]


def _hydrostaticGravity(db=None):
    """The case gravity vector as three strings, or None when gravity is off or (0 0 0) (the template value, which
    the person has not set): hydrostaticDisplacement then has no g to read and FoamFlow invents none."""
    from foamflow.coredb.general_db import GeneralDB
    db = _sdb(db)
    xp = GeneralDB.OPERATING_CONDITIONS_XPATH + '/gravity'
    try:
        if str(db.getAttribute(xp, 'disabled')).strip().lower() == 'true':
            return None
        vec = [str(c) for c in db.getVector(xp + '/direction')]
    except (LookupError, ValueError, TypeError, AttributeError):
        return None
    try:
        if all(float(c) == 0.0 for c in vec):
            return None
    except ValueError:
        return None
    return vec


StructuralDB.hydrostaticBoundaries = classmethod(lambda cls, rname, db=None: _hydrostaticBoundaries(rname, db))
StructuralDB.hydrostaticMissingLeaves = classmethod(lambda cls, bcid, db=None: _hydrostaticMissingLeaves(bcid, db))
StructuralDB.hydrostaticGravity = classmethod(lambda cls, db=None: _hydrostaticGravity(db))
StructuralDB.structuralConstraintLeaf = classmethod(
    lambda cls, db, xpath, bctype: _structuralConstraintLeaf(db, xpath, bctype))


def _hydrostaticLeafOk(leaf, text) -> bool:
    parts = str(text or '').split()
    try:
        [float(p) for p in parts]
    except ValueError:
        return False
    return len(parts) == (3 if leaf == 'liquidSurfacePoint' else 1)


# ---- FF-0769 (A2_NEEDS item 4): the region's D linear solver and d2dt2 scheme ----------------------------------
# v13 reads both from the region's own system/<region>/fvSolution and fvSchemes. Two optional leaves under
# /regions/region/structural/numerics: d2dt2Scheme (Euler | steadyState, the d2dt2Schemes default) and linearSolverD
# (linearSolverConfigType, the fields of /numericalConditions/linearSolvers/D). Absent = the case value, so a case
# that never sets them writes what it wrote before. Appended so no register-cited line moves.
D2DT2_SCHEMES = ('Euler', 'steadyState')
#: linearSolverConfigType's leaves, in schema order; 'final' is a dict of finalCorrectorConfigType leaves.
LINEAR_SOLVER_D_FIELDS = ('solver', 'preconditioner', 'tolerance', 'relTol', 'minIter', 'maxIter', 'smoother',
                          'preconditionerSmoother', 'preconditionerTolerance', 'preconditionerRelTol',
                          'cacheAgglomeration', 'nCellsInCoarsestLevel', 'agglomerator', 'mergeLevels', 'nSweeps',
                          'nPreSweeps', 'nPostSweeps', 'nVcycles', 'preconditionerCacheAgglomeration',
                          'directSolveCoarsest', 'interpolateCorrection', 'scaleCorrection', 'processorAgglomerator',
                          'nAgglomeratingCells', 'processorAgglomeration', 'final')
LINEAR_SOLVER_D_FINAL_FIELDS = ('solver', 'preconditioner', 'smoother', 'tolerance', 'relTol', 'maxIter',
                                'preconditionerTolerance', 'nPreSweeps', 'nVcycles')


def _children(db, xpath) -> dict:
    try:
        if not db.exists(xpath):
            return {}
        element = db.getElement(xpath)
    except (LookupError, ValueError):
        return {}
    out = {}
    for child in element:
        tag = child.tag.split('}', 1)[-1]
        if len(child):
            out[tag] = {c.tag.split('}', 1)[-1]: (c.text or '').strip() for c in child if (c.text or '').strip()}
        elif (child.text or '').strip():
            out[tag] = child.text.strip()
    return out


_regionNumericsBase = _regionNumerics


def _regionNumerics(rname, db=None) -> dict:  # noqa: F811 - plus d2dt2Scheme and linearSolverD
    """... and d2dt2Scheme (None = the case value) and linearSolverD ({field: value}, None = the case solver)."""
    db = _sdb(db)
    out = _regionNumericsBase(rname, db)
    base = _regionXPath(rname) + '/numerics'
    v = _value(db, base + '/d2dt2Scheme')
    out['d2dt2Scheme'] = v if v in D2DT2_SCHEMES else None
    out['linearSolverD'] = _children(db, base + '/linearSolverD') or None
    return out


_regionNumerics.__wrapped__ = _regionNumericsBase
_setRegionNumericsBase = _setRegionNumerics


def _linearSolverDText(values: dict) -> str:
    unknown = set(values) - set(LINEAR_SOLVER_D_FIELDS)
    if unknown:
        raise KeyError('linearSolverD: ' + ', '.join(sorted(unknown)))
    parts = []
    for field in LINEAR_SOLVER_D_FIELDS:
        v = values.get(field)
        if v is None or v == '' or v == {}:
            continue
        if field == 'final':
            bad = set(v) - set(LINEAR_SOLVER_D_FINAL_FIELDS)
            if bad:
                raise KeyError('linearSolverD.final: ' + ', '.join(sorted(bad)))
            inner = ''.join(f'<{k}>{v[k]}</{k}>' for k in LINEAR_SOLVER_D_FINAL_FIELDS
                            if v.get(k) not in (None, ''))
            if inner:
                parts.append(f'<final>{inner}</final>')
        else:
            parts.append(f'<{field}>{v}</{field}>')
    return ''.join(parts)


def _setRegionNumerics(db, rname, **values):  # noqa: F811 - plus d2dt2Scheme and linearSolverD
    """... d2dt2Scheme: 'Euler' | 'steadyState', None removes it (the case value). linearSolverD: {field: value}
    replaces the region's D solver as a whole (fields of linearSolvers/D, 'final' a dict); None or {} removes it.
    linearSolverD needs a 'solver' (an entry with no solver is the case solver, as for the case group)."""
    extra = {k: values.pop(k) for k in ('d2dt2Scheme', 'linearSolverD') if k in values}
    if 'd2dt2Scheme' in extra and extra['d2dt2Scheme'] not in (None, *D2DT2_SCHEMES):
        raise ValueError(f"d2dt2Scheme must be one of {', '.join(D2DT2_SCHEMES)} or None")
    solver_text = None
    if extra.get('linearSolverD'):
        if not str(extra['linearSolverD'].get('solver') or '').strip():
            raise ValueError('linearSolverD needs a solver')
        solver_text = _linearSolverDText(extra['linearSolverD'])
    _setRegionNumericsBase(db, rname, **values)
    if not extra:
        return
    if not _hasRegionElement(rname, db):
        raise LookupError(_regionXPath(rname))
    base = _regionXPath(rname) + '/numerics'
    if 'd2dt2Scheme' in extra:
        xpath = base + '/d2dt2Scheme'
        if db.exists(xpath):
            db.removeElement(xpath)
        if extra['d2dt2Scheme'] is not None:
            db.addElementFromString(base, f'<d2dt2Scheme xmlns="https://foamflow.org">{extra["d2dt2Scheme"]}'
                                          f'</d2dt2Scheme>')
    if 'linearSolverD' in extra:
        xpath = base + '/linearSolverD'
        if db.exists(xpath):
            db.removeElement(xpath)
        if solver_text:
            db.addElementFromString(base, f'<linearSolverD xmlns="https://foamflow.org">{solver_text}'
                                          f'</linearSolverD>')


_setRegionNumerics.__wrapped__ = _setRegionNumericsBase
StructuralDB.regionNumerics = classmethod(lambda cls, rname, db=None: _regionNumerics(rname, db))
StructuralDB.setRegionNumerics = classmethod(lambda cls, db, rname, **values: _setRegionNumerics(db, rname, **values))
StructuralDB.regionLinearSolverDXPath = classmethod(lambda cls, rname: _regionXPath(rname) + '/numerics/linearSolverD')


# ---- FF-1114c (R11.14 lane C, 2026-12-15): a structural region's run stop, PIMPLE residualControl D --------------
# foamMultiRun ends the run once every region's PIMPLE residualControl is met (pimpleMultiRegionControl.C:248-262,
# convergenceControl::endIfConverged); a solidDisplacement region states its D criterion in its own
# system/<region>/fvSolution (singleRegionConvergenceControl.C:41-75: one value per field). v13 has no default (no
# entry = no run stop on D), so the leaf is optional and empty means none. Not the corrector tolerance `D` of the same
# PIMPLE dict (correctorTolerance, solidDisplacement.C:59). Appended so no cited line moves.
RESIDUAL_CONTROL_D = 'residualControlD'
_regionNumericsBeforeResidualD = _regionNumerics


def _regionNumerics(rname, db=None) -> dict:  # noqa: F811 - plus residualControlD
    """... and residualControlD (the region's run-stop D residual; '' = none)."""
    db = _sdb(db)
    out = _regionNumericsBeforeResidualD(rname, db)
    out[RESIDUAL_CONTROL_D] = str(_value(db, _regionXPath(rname) + '/numerics/' + RESIDUAL_CONTROL_D, '') or '').strip()
    return out


_regionNumerics.__wrapped__ = _regionNumericsBeforeResidualD
_setRegionNumericsBeforeResidualD = _setRegionNumerics


def _setRegionNumerics(db, rname, **values):  # noqa: F811 - plus residualControlD
    """... residualControlD: a number text; '' or None removes it (no run stop on D)."""
    has = RESIDUAL_CONTROL_D in values
    text = values.pop(RESIDUAL_CONTROL_D, None)
    _setRegionNumericsBeforeResidualD(db, rname, **values)
    if not has:
        return
    if not _hasRegionElement(rname, db):
        raise LookupError(_regionXPath(rname))
    text = '' if text is None else str(text).strip()
    if text:
        float(text)  # ValueError for anything else
    base = _regionXPath(rname) + '/numerics'
    xpath = base + '/' + RESIDUAL_CONTROL_D
    if not text:
        if db.exists(xpath):
            db.removeElement(xpath)
    elif db.exists(xpath):
        db.setValue(xpath, text)
    else:
        db.addElementFromString(base, f'<{RESIDUAL_CONTROL_D} xmlns="https://foamflow.org">{text}'
                                      f'</{RESIDUAL_CONTROL_D}>')


_setRegionNumerics.__wrapped__ = _setRegionNumericsBeforeResidualD
StructuralDB.regionNumerics = classmethod(lambda cls, rname, db=None: _regionNumerics(rname, db))
StructuralDB.setRegionNumerics = classmethod(lambda cls, db, rname, **values: _setRegionNumerics(db, rname, **values))
