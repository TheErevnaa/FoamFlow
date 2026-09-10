# -*- coding: utf-8 -*-
from __future__ import annotations

from foamflow.openfoam.function_objects.collateral_fields import foHeatTransferCoefficientReport
from foamflow.openfoam.function_objects.collateral_fields import foMachNumberReport, foQReport
from foamflow.openfoam.function_objects.collateral_fields import foTotalPressureReport, foVorticityReport
from foamflow.openfoam.function_objects.collateral_fields import foWallHeatFluxReport, foWallShearStressReport
from foamflow.openfoam.function_objects.collateral_fields import foWallYPlusReport, foCelsiusTemperatureReport
from foamflow.openfoam.function_objects.collateral_fields import foCourantNoReport, foTurbulenceFieldsReport, foStreamLineReport
from foamflow.openfoam.function_objects.cut_layer_average import foCutLayerAverageReport
from foamflow.openfoam.function_objects.field_statistics import foFieldAverageReport, foFieldMinMaxReport
from foamflow.openfoam.function_objects.power import foPowerReport


def build_registry_report_function_object(
    key: str,
    region: str = '',
    patches: list[str] | None = None,
    fields: list[str] | None = None,
    direction: list[float] | None = None,
    layer_count: int = 3,
) -> dict | None:
    patches = patches or []
    fields = fields or ['p']
    direction = direction or [1, 0, 0]

    if key == 'fieldMinMax':
        return foFieldMinMaxReport(fields, region)
    if key == 'fieldAverage':
        return foFieldAverageReport(fields, region)
    if key == 'power':
        return foPowerReport(patches, region)
    if key == 'wallHeatFlux':
        return foWallHeatFluxReport(region)
    if key == 'wallShearStress':
        return foWallShearStressReport(region)
    if key == 'yPlus':
        return foWallYPlusReport(region)
    if key == 'heatTransferCoeff':
        return foHeatTransferCoefficientReport(region, patches)
    if key == 'vorticity':
        return foVorticityReport(region)
    if key == 'Q':
        return foQReport(region)
    if key == 'MachNo':
        return foMachNumberReport(region)
    if key == 'pressure_total':
        return foTotalPressureReport(region)
    if key == 'exprField_celsius':
        return foCelsiusTemperatureReport(region)
    if key == 'cutLayerAverage':
        return foCutLayerAverageReport(patches, fields, direction, layer_count, region)
    if key == 'CourantNo':
        return foCourantNoReport(region)
    if key == 'turbulenceFields':
        return foTurbulenceFieldsReport(fields, region)
    if key == 'streamLine':
        return foStreamLineReport(region)

    return None
