#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""physicalProperties of a fluid material with tabulated (p, T) properties.

GG-849..870, 872, 873, 957..979, 981..983, GG-1000. The v13 form, as the
wallBoiling tutorials write it (tutorials/multiphaseEuler/wallBoilingIATE/
constant/physicalProperties.gas + resources/thermoData/wallBoiling-vapour):

    thermoType
    {
        type            heRhoThermo;
        mixture         pureMixture;
        transport       tabulated;
        thermo          hTabulated;
        equationOfState rhoTabulated;
        specie          specie;
        energy          sensibleEnthalpy;
    }
    mixture
    {
        specie          { molWeight ...; }
        equationOfState { rho   { low (p T); high (p T); values m n (...); } }
        thermodynamics  { hf 0; sf 0; hs {...} Cp {...} Cv {...} }
        transport       { mu {...} kappa {...} }
    }

The thermoType is fixed: forTabulated.H:53-65 instantiates rhoTabulated with
hTabulatedThermo + tabulatedTransport only under sensibleEnthalpy (eTabulated
needs an `es` table, which the material does not hold), and only
rhoFluidThermos.C includes it, so the type is heRhoThermo. No constant
(rho/Cp/mu/Pr) entry is written: v13 reads none of them for this combination
(rhoTabulated.C:43, hTabulatedThermo.C:39-70, tabulatedTransport.C:43-49).
"""

from __future__ import annotations

from foamflow.base.material import tabulated; from foamflow.openfoam.generation_report import writer_fault
from foamflow.base.material.material import MaterialType, Phase


def tabulatedFluidDict(mid) -> dict | None:
    """The physicalProperties dictionary of `mid`, or None when it is not tabulated."""
    if not mid:
        return None
    from foamflow.coredb.coredb_reader import CoreDBReader
    from foamflow.coredb.material_db import MaterialDB

    db = CoreDBReader()
    path = MaterialDB.getXPath(mid)
    if MaterialDB.getType(mid) != MaterialType.NONMIXTURE:
        return None
    try:
        if not tabulated.selectsTables(db, path):   # the switch, or Table specifications (v70)
            return None
    except ValueError as ex:
        raise ValueError(f'{MaterialDB.getName(mid)}: {ex}') from None
    data = loadForWriting(db, path, MaterialDB.getName(mid))
    if (problem := windowProblem(db, mid, data)) is not None:
        raise ValueError(problem)
    return build(data, db.getValue(path + '/molecularWeight') if db.exists(path + '/molecularWeight') else None)


def build(data: tabulated.TabulatedThermo, molWeight=None) -> dict:
    mixture = {'specie': {'molWeight': molWeight or '28.96'}}
    for prop in tabulated.TABLE_PROPERTIES:
        block = mixture.setdefault(prop.block, {})
        if prop.block == 'thermodynamics' and 'hf' not in block:
            block['hf'] = data.hf
            block['sf'] = data.sf
        block[prop.key] = tabulated.foamTableDict(data.tables[prop.key])
    return {
        'thermoType': dict(tabulated.TABULATED_THERMO_TYPE),
        'mixture': mixture,
    }


# --------------------------------------------- Table specifications (v70)
#
# 06_INTEGRATION_PLAN.md section 6 items 1, 2, 7. A material whose density,
# specific heat and transport are all `table` is written from its tables
# without the `tabulated/enabled` switch, and the case states are checked
# against the v13 margin rule (UniformTable2.C checkRange: fatal at or over
# `high`) here, in the writer, and by caseProblems() in the validator.

def loadForWriting(db, path: str, name: str) -> tabulated.TabulatedThermo:
    """The stored tables, refused unless every one v13 reads is present and
    valid. The `enabled` switch is not consulted: the caller has decided the
    material is written from its tables (switch or Table specifications)."""
    data = tabulated.load(db, path)
    data.enabled = True
    if (problem := data.problem()) is not None:
        raise ValueError(f'{name}: {problem}')
    return data


def specieBlocks(db, path: str, name: str) -> dict:
    """The thermodynamics / transport / equationOfState blocks of one specie
    of a tabulated mixture: the same tables as a pure fluid (hTabulatedThermo.C
    :39-70, tabulatedTransport.C:43-49, rhoTabulated.C:43), under the specie's
    own sub-dictionary (valueMulticomponentMixture, the only mixture
    rhoFluidMulticomponentThermos.C:85-91 builds over forTabulated)."""
    return build(loadForWriting(db, path, name))['mixture']


# The boundary types whose constant temperature is a state the thermo
# evaluates on inflow; walls are counted when their temperature is fixed.
INFLOW_TYPES = frozenset({
    'velocityInlet', 'flowRateInlet', 'pressureInlet', 'intakeFan', 'ablInlet',
    'openChannelInlet', 'freeStream',
    'supersonicInflow', 'supersonicFreestream'})


def _float(db, xpath):
    try:
        return float(db.getValue(xpath)) if db.exists(xpath) else None
    except (TypeError, ValueError, LookupError):
        return None


def _regionMaterials(db, rname) -> set:
    from foamflow.coredb.region_db import RegionDB
    rx = RegionDB.getXPath(rname)
    used = set()
    for leaf in ('/material', '/secondaryMaterials'):
        if db.exists(rx + leaf):
            used.update((db.getValue(rx + leaf) or '').split())
    return used


def _regionsUsing(db, mid) -> list:
    from foamflow.coredb.material_db import MaterialDB
    owners = {str(mid)}
    try:
        if MaterialDB.getType(mid) == MaterialType.SPECIE:
            owners.add(str(MaterialDB.getMixture(mid)))
    except (LookupError, ValueError, TypeError):
        pass
    return [rname for rname in db.getRegions() if _regionMaterials(db, rname) & owners]


def caseStates(db, mid) -> tuple:
    """The absolute pressures [Pa] and temperatures [K] the case sets where
    `mid` is used: operating + initial (gauge) pressure and initial
    temperature of each region holding it, the constant temperature of its
    inflow boundaries and the fixed temperature of its walls. These are the
    states known before the run; the solution may still leave the box."""
    from foamflow.coredb.region_db import RegionDB
    op = _float(db, '/general/operatingConditions/pressure') or 0.0
    pressures, temperatures = [], []
    for rname in _regionsUsing(db, mid):
        rx = RegionDB.getXPath(rname)
        p = _float(db, rx + '/initialization/initialValues/pressure')
        if p is not None:
            pressures.append(op + p)
        # Euler-Euler: an explicit per-phase initial value (scalarFields
        # T.<phase>) replaces the region temperature for that phase, on its
        # constant inflow boundaries too (boundary_conditions/t.py).
        phaseT = _phaseTemperature(db, rname, mid)
        T = phaseT if phaseT is not None else _float(db, rx + '/initialization/initialValues/temperature')
        if T is not None:
            temperatures.append(T)
        for bc in db.getElements(rx + '/boundaryConditions/boundaryCondition') or []:
            bx = f'{rx}/boundaryConditions/boundaryCondition[@bcid="{bc.get("bcid")}"]'
            kind = db.getValue(bx + '/physicalType') if db.exists(bx + '/physicalType') else ''
            if kind in INFLOW_TYPES:
                fixed = (db.exists(bx + '/temperature/profile')
                         and db.getValue(bx + '/temperature/profile') == 'constant')
            elif kind == 'wall':
                fixed = (db.exists(bx + '/wall/heatTransfer/type')
                         and db.getValue(bx + '/wall/heatTransfer/type') == 'constantTemperature')
            else:
                fixed = False
            if not fixed:
                continue
            T = phaseT if (phaseT is not None and kind in INFLOW_TYPES) else _float(db, bx + '/temperature/constant')
            if T is not None:
                temperatures.append(T)
    return pressures, temperatures


def _phaseTemperature(db, rname, mid):
    from foamflow.coredb.material_db import MaterialDB
    try:
        from foamflow.coredb.initialization_db import InitializationDB
        value = InitializationDB.getScalarFields(rname, None, db=db).get(f'T.{MaterialDB.getOpenfoamName(mid)}')
        return float(value) if value is not None else None
    except Exception as exc:  # noqa: BLE001 -- no per-phase override readable: the region value applies
        writer_fault('tabulated_thermo._phaseTemperature', exc); return None


def windowProblem(db, mid, data: tabulated.TabulatedThermo):
    """The v13 margin rule (fatal at or over `high`) against the case states."""
    from foamflow.coredb.material_db import MaterialDB
    pressures, temperatures = caseStates(db, mid)
    return tabulated.windowProblem(data, pressures, temperatures, MaterialDB.getName(mid))


def caseProblems(db=None) -> list:
    """Every tabulated material the case uses that v13 would refuse or stop on:
    a partial Table set, a missing or invalid table, or a case state outside a
    table's window. The validator half of the writer's refusals."""
    from foamflow.coredb.coredb_reader import CoreDBReader
    from foamflow.coredb.material_db import MaterialDB
    db = db or CoreDBReader()
    used = set()
    for rname in db.getRegions():
        used |= _regionMaterials(db, rname)
    mids = set(used)
    for m in used:
        try:
            if MaterialDB.getType(m) == MaterialType.MIXTURE:
                mids.update(MaterialDB.getSpecies(m).keys())
        except (LookupError, ValueError, TypeError):
            continue
    problems = []
    for m in sorted(mids):
        try:
            path = MaterialDB.getXPath(m)
            name = MaterialDB.getName(m)
            mtype = MaterialDB.getType(m)
            if MaterialDB.getPhase(m) == Phase.SOLID:
                continue  # FA-RL7-8: solid Cv / kappa tables are applySolidTables' (forSolids.H:61-68)
        except (LookupError, ValueError, TypeError):
            continue
        try:
            if mtype == MaterialType.MIXTURE:
                if (problem := tabulated.specProblem(tabulated.tableSpecs(db, path))) is not None:
                    problems.append(f'{name}: {problem}')
                continue
            if mtype == MaterialType.SPECIE:
                # a specie is written from its tables when its mixture is
                mixture = MaterialDB.getMixture(m)
                if not all(tabulated.tableSpecs(db, MaterialDB.getXPath(mixture)).values()):
                    continue
            elif not tabulated.selectsTables(db, path):
                continue
            data = loadForWriting(db, path, name)
            if (problem := windowProblem(db, m, data)) is not None:
                problems.append(problem)
        except ValueError as ex:
            text = str(ex)
            problems.append(text if text.startswith(f'{name}: ') else f'{name}: {text}')
    return problems
