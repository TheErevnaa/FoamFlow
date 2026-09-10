#!/usr/bin/env python
# -*- coding: utf-8 -*-

from foamflow.coredb.coredb_reader import CoreDBReader
from foamflow.coredb.general_db import GeneralDB
from foamflow.coredb.numerical_db import NumericalDB


def _foAgeBase():
    data = {
        'type': 'age',
        # OpenFOAM 13 solvers auto-load libfieldFunctionObjects; the codebase
        # convention (TestCollateralFieldsNoLibs) is to omit the libs entry.
        'tolerance': CoreDBReader().getValue(NumericalDB.CONVERGENCE_CRITERIA_XPATH + '/momentum/absolute'),
        'nCorr': 1000,
    }

    return data


def _foHeatTransferCoefficientBase(patches):
    data = {
        'type': 'heatTransferCoeff',

        'htcModel': 'localReferenceTemperature',
        'field': 'T',
        'result': 'heatTransferCoeff',
        'UInf': [0, 0, 0],
        'rho': 'rhoInf',

        'patches': patches
    }

    return data


def _foMachNumberBase():
    data = {
        'type': 'MachNo',

        'result': 'Mach'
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

        'mode': 'total',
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

        'writeToFile': 'false'
    }

    return data


def _foWallShearStressBase():
    data = {
        'type': 'wallShearStress',

        'writeToFile': 'false'
    }

    return data


def _foWallYPlusBase():
    data = {
        'type': 'yPlus',

        'writeToFile': 'false'
    }

    return data


def _foCelsiusTemperatureBase():
    data = {
        'type': 'exprField',
        'field': 'TCelsius',
        'expression': '"T - 273.15"',
        'dimensions': '[0 0 0 1 0 0 0]',
        'autowrite': 'true',

        'writeToFile': 'false'
    }

    return data


def _additionalEntriesForMonitor(rname: str, interval):
    if GeneralDB.isTimeTransient():
        data =  {
            'executeControl': 'timeStep',
            'executeInterval': interval,
            'writeControl': 'timeStep',
            'writeInterval': interval,
        }
    else:
        data = {
            'executeControl': 'timeStep',
            'writeControl': 'onEnd',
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
            'executeControl': 'onEnd',
            'writeControl': 'onEnd',
        }

    if rname != '':
        data.update({'region': rname})

    return data


def foAgeMonitor(rname: str, interval):
    data = _foAgeBase()
    data.update(_additionalEntriesForMonitor(rname, interval))

    return data


def foHeatTransferCoefficientMonitor(rname: str, patches, interval):
    data = _foHeatTransferCoefficientBase(patches)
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

    return data


def foVorticityMonitor(rname: str, interval):
    data = _foVorticityBase()
    data.update(_additionalEntriesForMonitor(rname, interval))

    return data


def foWallHeatFluxMonitor(rname: str, interval):
    data = _foWallHeatFluxBase()
    data.update(_additionalEntriesForMonitor(rname, interval))

    return data


def foWallShearStressMonitor(rname: str, interval):
    data = _foWallShearStressBase()
    data.update(_additionalEntriesForMonitor(rname, interval))

    return data


def foWallYPlusMonitor(rname: str, interval):
    data = _foWallYPlusBase()
    data.update(_additionalEntriesForMonitor(rname, interval))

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
            expressionText='T - 273.15',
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
    data = _foHeatTransferCoefficientBase(patches)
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

    return data


def foVorticityReport(rname: str):
    data = _foVorticityBase()
    data.update(_additionalEntriesForReport(rname))

    return data


def foWallHeatFluxReport(rname: str):
    data = _foWallHeatFluxBase()
    data.update(_additionalEntriesForReport(rname))

    return data


def foWallShearStressReport(rname: str):
    data = _foWallShearStressBase()
    data.update(_additionalEntriesForReport(rname))

    return data


def foWallYPlusReport(rname: str):
    data = _foWallYPlusBase()
    data.update(_additionalEntriesForReport(rname))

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
            expressionText='T - 273.15',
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
        'type': 'solverInfo',
        'fields': fields,
        'writeResidualFields': 'no',
    }


def foResidualsMonitor(fields: list[str], rname: str, interval: int) -> dict:
    data = _foResidualsBase(fields)
    data.update(_additionalEntriesForMonitor(rname, interval))
    return data


def _foCourantNoBase() -> dict:
    return {
        'type': 'CourantNo',
    }


def foCourantNoMonitor(rname: str, interval: int) -> dict:
    data = _foCourantNoBase()
    data.update(_additionalEntriesForMonitor(rname, interval))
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
    data.update(_additionalEntriesForMonitor(rname, interval))
    return data


def foTurbulenceFieldsReport(fields: list[str], rname: str) -> dict:
    data = _foTurbulenceFieldsBase(fields)
    data.update(_additionalEntriesForReport(rname))
    return data


def _foStreamLineBase() -> dict:
    return {
        'type': 'streamLine',
        'setFormat': 'vtk',
        'direction': 'forward',
        'lifeTime': 10000,
        'cloud': 'streamLines',
        'seedSampleSet': {
            'type': 'uniform',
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
