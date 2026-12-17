#!/usr/bin/env python
# -*- coding: utf-8 -*-

from foamflow.coredb.coredb_reader import CoreDBReader
from foamflow.coredb.general_db import GeneralDB
from foamflow.coredb.numerical_db import NumericalDB


# AUD-034: the streamlines `direction` words (streamlines.C), shared with the Monitors dialog.
STREAMLINE_DIRECTIONS = ('forward', 'backward', 'both')  # FA-A29-2: v13 streamlines.C:73-79


def _foAgeBase():
    data = {
        'type': 'age',
        # OpenFOAM 13 solvers auto-load libfieldFunctionObjects; the codebase
        # convention (TestCollateralFieldsNoLibs) is to omit the libs entry.
        'tolerance': CoreDBReader().getValue(NumericalDB.CONVERGENCE_CRITERIA_XPATH + '/momentum/absolute'),
        'nCorr': 1000,
    }

    return data


def _foHeatTransferCoefficientBase(patches, rname: str = ''):
    data = {
        'type': 'wallHeatTransferCoeff',  # FF-0104: v13's name

        'model': 'kappaEff',
        **_wallHeatTransferCoeffCoefficients(rname),  # Pr Prt rho Cp
        # FF-0104: htcModel/field/result/UInf/rho were ESI's
        # heatTransferCoeff keys; v13 reads none of them. See
        # _wallHeatTransferCoeffCoefficients at the end of this file.

        'patches': patches
    }

    return data


def _foMachNumberBase():
    data = {
        'type': 'MachNo',

        'result': 'Ma'  # R2-fix2 K GG-788: v13 MachNo.C:87 default name
    }

    return data


def _foQBase():
    data = {
        'type': 'Q',

        'result': 'Q'
    }

    return data


def _foTotalPressureBase():
    data = {
        'type': 'pressure',

        'calcTotal': 'yes', 'pRef': 0, 'calcCoeff': 'no',  # FF-H1054: v13 keys
        'result': 'totalPressure'
    }

    return data


def _foVorticityBase():
    data = {
        'type': 'vorticity',

        'result': 'vorticity'
    }

    return data


def _foWallHeatFluxBase():
    data = {
        'type': 'wallHeatFlux',

    }

    return data


def _foWallShearStressBase():
    data = {
        'type': 'wallShearStress',

    }

    return data


def _foWallYPlusBase():
    data = {
        'type': 'yPlus',

    }

    return data


def _foCelsiusTemperatureBase():
    data = {
        'type': 'exprField',
        'field': 'TCelsius',
        'expression': '"T - 273.15"',
        'dimensions': '[0 0 0 1 0 0 0]',
        'autowrite': 'true',

    }

    return data


def _additionalEntriesForMonitor(rname: str, interval):
    # FA-A29-1: steady and transient alike (a steady onEnd became `none`, which v13 never writes, timeControl.C:340-343)
    data = {
        'executeControl': 'timeStep',
        'executeInterval': interval,
        'writeControl': 'writeTime',  # FF-1117f: a monitor reads the field from memory (fieldExpression.C:80-102);
        'writeInterval': 1,           # it is written at write times as v13 caseDicts/functions/fields/vorticity:20
    }

    if rname != '':
        data.update({'region': rname})

    return data


def _additionalEntriesForReport(rname: str):
    if GeneralDB.isTimeTransient():
        data = {
            'executeControl': 'writeTime',
            'executeInterval': 1,
            'writeControl': 'writeTime',
            'writeInterval': 1,
        }
    else:
        data = {
            'executeControl': 'writeTime',  # FF-H1054: v13 has no onEnd
            'writeControl': 'writeTime',
        }

    if rname != '':
        data.update({'region': rname})

    return data


def foAgeMonitor(rname: str, interval):
    data = _foAgeBase()
    data.update(_additionalEntriesForMonitor(rname, interval))

    return data


def foAgeCollateral(rname: str):
    """FF-1114i: the ticked Age collateral field (Numerics > Advanced) is a field to save, computed on the developed
    flow when fields are written, as the v13 tutorial does (foamPostProcess -func age -latestTime after foamRun). At
    every time step from iteration 1 a case that starts from rest has zero flux, the age equation (div(phi,age), no
    diffusion) a zero diagonal, and DILU divides by zero (age.C:137-256 -> fvMatrix::solve). A monitor that reads
    age at every step still gets the time-step entries (ControlDict._appendCollateralFOSinglePhase).
    executeAtStart no: every function object also executes once at the start time (functionObjectList::start,
    timeControlFunctionObject.C:93; default true, functionObject.C:53/153), on the initial fields; from rest that
    solve aborts the same way before Time = 1 (v13 run of roomResidenceTime on a test PC, 2026-12-15)."""
    data = _foAgeBase()
    data.update({'executeControl': 'writeTime', 'writeControl': 'writeTime', 'executeAtStart': 'no'})
    if rname != '':
        data.update({'region': rname})

    return data


def foHeatTransferCoefficientMonitor(rname: str, patches, interval):
    data = _foHeatTransferCoefficientBase(patches, rname)
    data.update(_additionalEntriesForMonitor(rname, interval))

    return data


def foMachNumberMonitor(rname: str, interval):
    data = _foMachNumberBase()
    data.update(_additionalEntriesForMonitor(rname, interval))

    return data


def foQMonitor(rname: str, interval):
    data = _foQBase()
    data.update(_additionalEntriesForMonitor(rname, interval))

    return data


def foTotalPressureMonitor(rname: str, interval):
    data = _foTotalPressureBase()
    data.update(_additionalEntriesForMonitor(rname, interval))
    from foamflow.openfoam.function_objects.case_density import pressureRhoEntries
    data.update(pressureRhoEntries())  # FA-A55-11: v13 pressure.C:66-78, 223-226

    return data


def foVorticityMonitor(rname: str, interval):
    data = _foVorticityBase()
    data.update(_additionalEntriesForMonitor(rname, interval))

    return data


def foWallHeatFluxMonitor(rname: str, interval):
    data = _foWallHeatFluxBase()
    data.update(_additionalEntriesForMonitor(rname, interval))
    _addEulerPhase(data, rname)  # GG-350: wallHeatFlux.C:140 reads `phase`

    return data


def foWallShearStressMonitor(rname: str, interval):
    data = _foWallShearStressBase()
    data.update(_additionalEntriesForMonitor(rname, interval))
    _addEulerPhase(data, rname)  # LWB-111
    return data


def foWallYPlusMonitor(rname: str, interval):
    data = _foWallYPlusBase()
    data.update(_additionalEntriesForMonitor(rname, interval))
    _addEulerPhase(data, rname)  # LWB-111
    return data


def foCelsiusTemperatureMonitor(rname: str, interval):
    from foamflow.openfoam.backend_capabilities import get_capabilities
    caps = get_capabilities()
    if caps.supports_codedFunctionObject:
        from foamflow.base.expression.expression import ExpressionConfiguration
        from foamflow.openfoam.function_objects.expression_codegen import generate_coded_fo
        from uuid import UUID
        celsius_uuid = UUID('c0000000-0000-0000-0000-000000000000')
        expr = ExpressionConfiguration(
            uuid=celsius_uuid,
            name='TCelsius',
            expressionText='T - 273.15*K_',
            dimensions='[0 0 0 1 0 0 0]',
            fieldName='TCelsius',
            region=rname
        )
        return generate_coded_fo(expr, region=rname, interval=interval, report=False)

    data = _foCelsiusTemperatureBase()
    data.update(_additionalEntriesForMonitor(rname, interval))

    return data


def foAgeReport(rname: str):
    data = _foAgeBase()
    data.update(_additionalEntriesForReport(rname))

    return data


def foHeatTransferCoefficientReport(rname: str, patches):
    data = _foHeatTransferCoefficientBase(patches, rname)
    data.update(_additionalEntriesForReport(rname))

    return data


def foMachNumberReport(rname: str):
    data = _foMachNumberBase()
    data.update(_additionalEntriesForReport(rname))

    return data


def foQReport(rname: str):
    data = _foQBase()
    data.update(_additionalEntriesForReport(rname))

    return data


def foTotalPressureReport(rname: str):
    data = _foTotalPressureBase()
    data.update(_additionalEntriesForReport(rname))
    from foamflow.openfoam.function_objects.case_density import pressureRhoEntries
    data.update(pressureRhoEntries())  # FA-A55-11: v13 pressure.C:66-78, 223-226

    return data


def foVorticityReport(rname: str):
    data = _foVorticityBase()
    data.update(_additionalEntriesForReport(rname))

    return data


def foWallHeatFluxReport(rname: str):
    data = _foWallHeatFluxBase()
    data.update(_additionalEntriesForReport(rname))
    _addEulerPhase(data, rname)  # GG-350

    return data


def foWallShearStressReport(rname: str):
    data = _foWallShearStressBase()
    data.update(_additionalEntriesForReport(rname))
    _addEulerPhase(data, rname)  # LWB-111
    return data


def foWallYPlusReport(rname: str):
    data = _foWallYPlusBase()
    data.update(_additionalEntriesForReport(rname))
    _addEulerPhase(data, rname)  # LWB-111
    return data


def foCelsiusTemperatureReport(rname: str):
    from foamflow.openfoam.backend_capabilities import get_capabilities
    caps = get_capabilities()
    if caps.supports_codedFunctionObject:
        from foamflow.base.expression.expression import ExpressionConfiguration
        from foamflow.openfoam.function_objects.expression_codegen import generate_coded_fo
        from uuid import UUID
        celsius_uuid = UUID('c0000000-0000-0000-0000-000000000000')
        expr = ExpressionConfiguration(
            uuid=celsius_uuid,
            name='TCelsius',
            expressionText='T - 273.15*K_',
            dimensions='[0 0 0 1 0 0 0]',
            fieldName='TCelsius',
            region=rname
        )
        return generate_coded_fo(expr, region=rname, interval=None, report=True)

    data = _foCelsiusTemperatureBase()
    data.update(_additionalEntriesForReport(rname))

    return data


def _foResidualsBase(fields: list[str]) -> dict:
    return {
        'type': 'residuals',  # FF-0104: v13's name, not ESI's solverInfo
        'fields': fields,
        # FF-0104: ESI's writeResidualFields dropped: v13 never reads it
    }


def foResidualsMonitor(fields: list[str], rname: str, interval: int) -> dict:
    data = _foResidualsBase(fields)
    data.update(_stepEntriesForMonitor(rname, interval))
    return data


def _foCourantNoBase() -> dict:
    return {
        'type': 'CourantNo',
    }


def foCourantNoMonitor(rname: str, interval: int) -> dict:
    data = _foCourantNoBase()
    data.update(_stepEntriesForMonitor(rname, interval))
    return data


def foCourantNoReport(rname: str) -> dict:
    data = _foCourantNoBase()
    data.update(_additionalEntriesForReport(rname))
    return data


def _foTurbulenceFieldsBase(fields: list[str]) -> dict:
    return {
        'type': 'turbulenceFields',
        'fields': fields,
    }


def foTurbulenceFieldsMonitor(fields: list[str], rname: str, interval: int) -> dict:
    data = _foTurbulenceFieldsBase(fields)
    data.update(_stepEntriesForMonitor(rname, interval))
    return data


def foTurbulenceFieldsReport(fields: list[str], rname: str) -> dict:
    data = _foTurbulenceFieldsBase(fields)
    data.update(_additionalEntriesForReport(rname))
    return data


def _foStreamLineBase() -> dict:
    return {
        'type': 'streamlines',  # FF-0104: v13's name, not streamLine
        'setFormat': 'vtk',
        'direction': 'forward',
        'lifeTime': 10000, 'nSubCycle': 5,  # v13 streamlines needs nSubCycle or trackLength; without either the read stops (E0-S4)
        'cloudName': 'streamLines',  # FF-0104: v13 reads cloudName
        'seedSampleSet': {
            'type': 'lineUniform',  # FF-0104: v13's sampledSet name
            'axis': 'x',
            'start': [0.0, 0.0, 0.0],
            'end': [1.0, 0.0, 0.0],
            'nPoints': 10,
        },
        'fields': ['U'],
    }


def foStreamLineReport(rname: str) -> dict:
    data = _foStreamLineBase()
    data.update(_additionalEntriesForReport(rname))
    return data


STREAMLINE_SEED_TYPES = ('lineUniform', 'points', 'sphereRandom', 'boundaryRandom')


def applyStreamLineOptions(data: dict, options: dict | None, fields=None) -> dict:
    """R2-fix5 GFOS MA-040: streamlines.C:110-170 and the sampledSet types it seeds from.

    options: seedType (lineUniform | points | sphereRandom | boundaryRandom) with start/end/nPoints,
    points/ordered, centre/radius/nPoints, patches/nPoints; trackLength (replaces nSubCycle),
    nSubCycle, lifeTime, direction, writeAge (v13 default true), outside (default false)."""
    options = options or {}
    if fields:
        data['fields'] = list(fields)
    seedType = options.get('seedType') or 'lineUniform'
    if seedType not in STREAMLINE_SEED_TYPES:
        raise ValueError(f'streamlines seed set {seedType!r} is not one of {STREAMLINE_SEED_TYPES}')
    if seedType != 'lineUniform' or any(k in options for k in ('start', 'end', 'nPoints')):
        seed = {'type': seedType, 'axis': 'x'}
        if seedType == 'lineUniform':
            seed.update({'start': [float(v) for v in options.get('start', [0, 0, 0])],
                         'end': [float(v) for v in options.get('end', [1, 0, 0])],
                         'nPoints': int(options.get('nPoints', 10))})
        elif seedType == 'points':
            points = [[float(v) for v in p] for p in options.get('points') or []]
            if not points:
                raise ValueError('streamlines seed set points needs at least one point')
            seed.update({'points': points, 'ordered': 'true' if options.get('ordered') else 'false'})
        elif seedType == 'sphereRandom':
            seed.update({'centre': [float(v) for v in options.get('centre', [0, 0, 0])],
                         'radius': float(options.get('radius', 1.0)),
                         'nPoints': int(options.get('nPoints', 10))})
        else:
            patches = [str(p) for p in options.get('patches') or []]
            if not patches:
                raise ValueError('streamlines seed set boundaryRandom needs at least one patch')
            seed.update({'patches': patches, 'nPoints': int(options.get('nPoints', 10))})
        data['seedSampleSet'] = seed
    if options.get('trackLength') not in (None, '', 0):
        data.pop('nSubCycle', None)  # streamlines.C:132-140 refuses both
        data['trackLength'] = float(options['trackLength'])
    elif options.get('nSubCycle') not in (None, ''):
        data['nSubCycle'] = int(options['nSubCycle'])
    if options.get('lifeTime') not in (None, ''):
        data['lifeTime'] = int(options['lifeTime'])
    if (direction := LEGACY_STREAMLINE_DIRECTIONS.get(options.get('direction'), options.get('direction'))) in STREAMLINE_DIRECTIONS:
        data['direction'] = direction
    if 'writeAge' in options and not options['writeAge']:
        data['writeAge'] = 'false'
    data.update({'outside': 'true'} if options.get('outside') else {})
    data.update({'U': options['velocity']} if options.get('velocity') else {})  # streamlines.C: U, default U
    return data


def foStreamLineMonitor(fields: list[str], rname: str, interval: int, options: dict | None = None) -> dict:
    data = _foStreamLineBase()
    # steady: write time (v13 has no onEnd control, FF-H1054)
    data.update(_additionalEntriesForMonitor(rname, interval) if GeneralDB.isTimeTransient()  # FF-1117l: tracks at write times
                else _additionalEntriesForReport(rname))
    return applyStreamLineOptions(data, options, fields)


def _wallHeatTransferCoeffCoefficients(rname: str) -> dict:
    """Pr, Prt, rho and Cp for v13's `wallHeatTransferCoeff`. FF-0104.

    The name this writer used to emit -- `heatTransferCoeff` -- is ESI's, and
    v13 does not register it, so the run stopped at `functionObject::New` with
    `Unknown function type`. Its v13 counterpart is a different DICTIONARY as
    well as a different word: the model is runtime-selected by `model`
    (default `kappaEff`), and `kappaEff::read` reads `Pr` and `Prt`
    unconditionally, so neither is optional. `rho` and `Cp` are read only when
    no `basicThermo` object is registered -- they are emitted anyway because
    the report workflow can build this function object without the energy
    gate the collateral-fields path applies, and an unread key is free.

    The same correction renamed two siblings in place above: `solverInfo`
    became `residuals` (v13 registers `residuals` in libutilityFunctionObjects
    and reads only `fields`; residuals.C calls resetName(typeName), so it
    writes to postProcessing/residuals/<time>/), and `streamLine` became
    `streamlines`, whose seed set is the same fault one level down: `uniform`
    is ESI's sampledSet name and v13 has `lineUniform`, and `cloud` is
    `cloudName`. `lifeTime` keeps its capital T -- streamlines.C reads
    "lifeTime".

    Every lookup falls back rather than raising: a function object that cannot
    be written is worse than one written with air-like defaults, and the
    values are the same ones `physical_properties.py` already falls back to.
    """
    from foamflow.coredb.material_db import MaterialDB
    from foamflow.coredb.region_db import RegionDB
    from foamflow.coredb.turbulence_model_db import TurbulenceModelsDB

    db = CoreDBReader()

    try:
        prt = float(TurbulenceModelsDB.getEnergyPrandtlNumber())
    except (LookupError, ValueError, TypeError, AttributeError):
        prt = 1.0

    pr, rho, cp = 0.7, 1.0, 1005.0
    try:
        mid = RegionDB.getMaterial(rname)
        xpath = MaterialDB.getXPath(mid)
        rho = db.getDensity([(mid, 1)], *_htcState(rname))
        mu = db.getViscosity([(mid, 1)], _htcState(rname)[0])
        cp = float(db.getValue(xpath + '/specificHeat/constant'))
        kk = float(db.getValue(xpath + '/transport/thermalConductivity'))
        if mu > 0.0 and kk > 0.0:
            pr = cp * mu / kk
        # R2-fix5 GFOS X-collateral-Pr (GG-177): the Pr typed for constant transport wins over Cp*mu/k
        from foamflow.openfoam.constant.specie_extras import explicitPrandtl
        if (explicit := explicitPrandtl(db, xpath)) is not None:
            pr = explicit
    except (LookupError, ValueError, TypeError, AttributeError, ZeroDivisionError):
        pass

    return {'Pr': pr, 'Prt': prt, 'rho': rho, 'Cp': cp}


# FF-H1054. Two v13 corrections above, written in place so no line moves:
#
# - _foTotalPressureBase: `mode total` is ESI's. v13's pressure::read looks up
#   calcTotal and calcCoeff unconditionally, and pRef when calcTotal is set
#   (etc/caseDicts/functions/pressure/totalPressureCompressible.cfg), so the
#   old entry stopped foamPostProcess and the solver alike with "keyword
#   calcTotal is undefined". Kinematic p is scaled by rhoInf (default 1), so
#   the result keeps the units of the case's own p.
# - _additionalEntriesForReport, steady branch: `onEnd` is not a v13 time
#   control. timeControl.C's enumeration is timeStep writeTime outputTime
#   adjustableRunTime runTime runTimes clockTime cpuTime none, and an unknown
#   word is a FatalIOError while the function object is built. v13's own
#   caseDicts (fields/Q, fields/wallShearStress, ...) use writeTime for both,
#   and foamPostProcess executes and writes every function object whatever
#   its controls (postProcess in timeControlFunctionObject.C).


# triage17 (2026-10-17). `_wallHeatTransferCoeffCoefficients` evaluated rho and
# mu at T = 0 K, p = 0 Pa: a Sutherland material whose S is 0 divided by zero
# (c1 T^1.5 / (T + S)) and the HTC/Wall-heat-flux monitor stopped the whole
# case write. They are now evaluated at the region's initial temperature and
# pressure, and a ZeroDivisionError falls back like every other lookup there.
def _htcState(rname):
    """(T, p) to evaluate material properties at for the HTC coefficients."""
    from foamflow.coredb.region_db import RegionDB
    db = CoreDBReader()
    base = RegionDB.getXPath(rname) + '/initialization/initialValues/'
    out = []
    for leaf, default in (('temperature', 300.0), ('pressure', 101325.0)):
        try:
            v = float(db.getValue(base + leaf))
        except (LookupError, ValueError, TypeError, AttributeError):
            v = default
        out.append(v if v > 0.0 else default)
    return tuple(out)

# --------------------------------------------------------------------------- #
# W3-P2: the Celsius Temperature collateral field as two function objects v13
# really has, for the `foamPostProcess -dict` run of collateralFieldDict.
#
# foCelsiusTemperatureReport above builds a `coded` function object (exprField
# is not a v13 type). Run by foamPostProcess it failed both ways:
# - steady: `_timing_entries(report=True)` gives executeControl/writeControl
#   `onEnd`, and v13 stops with "onEnd is not in enumeration" (rc 1);
# - transient: it compiles and executes, but stores TCelsius with AUTO_WRITE and
#   writes nothing itself (codeWrite only refreshes it). foamPostProcess never
#   writes the object registry, so no TCelsius file appears; the run exits 0
#   and missingCollateralResults turns it into rc 1.
# GraphicDialog then showed "Calculation failed" on every island.
#
# v13's `uniform` (src/functionObjects/field/uniform) creates a uniform field of
# given type, dimensions and value; `subtract` (fieldsExpression) subtracts the
# remaining fields from the first and writes `result`. Both are in
# libfieldFunctionObjects, which postProcessDict names from the types. The
# offset is executed but never written (writeControl none: timeControl.C
# returns false for it), so only TCelsius -- the name the GUI loads
# (solver_field.SOLVER_FIELDS) -- lands in the time directory. No compiler is
# needed.
# --------------------------------------------------------------------------- #
CELSIUS_OFFSET_FIELD = 'TCelsiusOffset'
CELSIUS_FIELD = 'TCelsius'


def foCelsiusTemperatureOffsetReport(rname: str):
    """`uniform` 273.15 K, in kelvin like T, executed before the subtraction."""
    data = {
        'type': 'uniform',
        'fieldType': 'volScalarField',
        'field': CELSIUS_OFFSET_FIELD,
        'dimensions': '[0 0 0 1 0 0 0]',
        'value': 273.15,
    }
    data.update(_additionalEntriesForReport(rname))
    data['writeControl'] = 'none'   # executed, never written

    return data


def foCelsiusTemperatureSubtractReport(rname: str):
    """`subtract`: TCelsius = T - TCelsiusOffset, written at the time processed."""
    data = {
        'type': 'subtract',
        'fields': ['T', CELSIUS_OFFSET_FIELD],
        'result': CELSIUS_FIELD,
    }
    data.update(_additionalEntriesForReport(rname))

    return data

# --------------------------------------------------------------------------- #
# W3-P2: the function objects of a PhaseCollateralField (multiphaseEuler), as
# {name: function object}. Result names are `<single-phase result>.<phase>`,
# which is what solver_field.getSolverFieldName gives the GUI to load:
# TCelsius.<phase>, Q.<phase>, vorticity.<phase>, and v13's own
# groupName(type, phase) for wallShearStress / yPlus / wallHeatFlux.
# `timing` is _additionalEntriesForReport(rname) or ..ForMonitor(rname, n).
# --------------------------------------------------------------------------- #
def phaseCollateralFunctionObjects(field, rname: str, timing: dict) -> dict:
    from foamflow.base.field import CELSIUS_TEMPERATURE, Q, VORTICITY
    from foamflow.base.field import WALL_HEAT_FLUX, WALL_SHEAR_STRESS, WALL_Y_PLUS
    from foamflow.coredb.material_db import MaterialDB

    phase = MaterialDB.getOpenfoamName(field.mid)
    base = field.base
    if base == CELSIUS_TEMPERATURE:
        offset = dict(foCelsiusTemperatureOffsetReport(rname))
        offset.update(timing)
        offset['writeControl'] = 'none'   # executed, never written (solver runs)
        subtract = {'type': 'subtract', 'fields': [f'T.{phase}', CELSIUS_OFFSET_FIELD],
                    'result': f'{CELSIUS_FIELD}.{phase}'}
        subtract.update(timing)
        return {f'celsiusTemperatureOffset_{rname}': offset,
                f'celsiusTemperature_{phase}_{rname}': subtract}
    if base == Q:
        data = {'type': 'Q', 'field': f'U.{phase}', 'result': f'Q.{phase}'}
        name = f'collateralQ_{phase}_{rname}'
    elif base == VORTICITY:
        data = {'type': 'vorticity', 'field': f'U.{phase}', 'result': f'vorticity.{phase}'}
        name = f'collateralVorticity_{phase}_{rname}'
    elif base == WALL_SHEAR_STRESS:
        data = {'type': 'wallShearStress', 'phase': phase}
        name = f'collateralWallShearStress_{phase}_{rname}'
    elif base == WALL_Y_PLUS:
        data = {'type': 'yPlus', 'phase': phase}
        name = f'collateralWallYPlus_{phase}_{rname}'
    elif base == WALL_HEAT_FLUX:
        data = {'type': 'wallHeatFlux', 'phase': phase}
        name = f'collateralWallHeatFlux_{phase}_{rname}'
    else:
        raise ValueError(f'{base.codeName} is not offered per phase')
    data.update(timing)
    return {name: data}


# --------------------------------------------------------------------------- #
# LWB-111: in a multiphaseEuler region the momentum transport model is per
# phase (momentumTransport.<phase>), so yPlus / wallShearStress without a
# `phase` entry abort at the first step: yPlus.C:180 "Unable to find
# turbulence model in the database" (t170 Grossetete; the tutorial writes
# `phase liquid`). The continuous phase -- the region's primary material,
# euler_bc_policy.is_continuous -- is written. (Appended here, and the four
# writers above edited line-neutrally, so no register-cited line moves.)
# --------------------------------------------------------------------------- #
def _addEulerPhase(data: dict, rname: str) -> None:
    from foamflow.openfoam.v13.euler_bc_policy import is_multiphase_euler
    try:
        if not is_multiphase_euler():
            return
        from foamflow.coredb.material_db import MaterialDB
        from foamflow.coredb.region_db import RegionDB
        data['phase'] = MaterialDB.getOpenfoamName(RegionDB.getMaterial(rname))
    except (LookupError, ValueError, TypeError, AttributeError):
        return


# FA-A29-2: a stored `bidirectional` from an older project is read as v13's `both`.
LEGACY_STREAMLINE_DIRECTIONS = {'bidirectional': 'both'}


# FF-1117f (R11.15): the registry monitors whose Write Control row the Monitors dialog shows (residuals, CourantNo,
# turbulenceFields, streamlines) keep executing AND writing every `interval` steps, as the dialog says; only the
# collateral fields a monitor reads (_additionalEntriesForMonitor) write at write times.
def _stepEntriesForMonitor(rname: str, interval):
    data = dict(_additionalEntriesForMonitor(rname, interval))
    data.update({'writeControl': 'timeStep', 'writeInterval': interval})
    return data
