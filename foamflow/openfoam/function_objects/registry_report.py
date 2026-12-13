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
    userFields = list(fields or [])
    fields = fields or ['p']
    direction = direction or [1, 0, 0]

    if key == 'fieldMinMax':
        return foFieldMinMaxReport(fields, region)
    if key in POST_PROCESS_UNSUPPORTED:  # REP-21: foamPostProcess cannot run it
        return None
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
        data = foStreamLineReport(region)
        if userFields:  # FA-RL3-1: the Fields box is the streamlines `fields` entry (streamlines.C:110-170); unset stays (U)
            data['fields'] = userFields
        return data

    return None


# The keys build_registry_report_function_object builds. Any other report spec
# reaches 'Unsupported report function.' after the user filled the dialog, so the
# report menu lists only these (E0-S4). tests/test_e0_report_menu_lists_only_buildable.py
REPORT_BUILDER_KEYS = frozenset((
    'fieldMinMax',
    # REP-21: 'fieldAverage' is not a report (POST_PROCESS_UNSUPPORTED)
    'power',
    'wallHeatFlux',
    'wallShearStress',
    'yPlus',
    'heatTransferCoeff',
    'vorticity',
    'Q',
    'MachNo',
    'pressure_total',
    'exprField_celsius',
    'cutLayerAverage',
    'CourantNo',
    'turbulenceFields',
    'streamLine',
))


# W3-P2: the Report dialog's "Celsius Temperature" (exprField_celsius) is run by
# foamPostProcess (report_runner.runReport -> standaloneFunctionsDict), which never
# writes the object registry, so the coded FO's AUTO_WRITE TCelsius was never
# written: rc 0, no output, "OpenFOAM finished without writing any output". The
# report's result IS that field, so its codeWrite writes it explicitly.
# v13 has no single field FO for T - 273.15 (scale only multiplies).
# tests/test_w3p2_report_celsius_writes_its_field.py
_buildRegistryReportFunctionObjectNoWrite = build_registry_report_function_object


def build_registry_report_function_object(key: str, region: str = '', patches=None, fields=None,
                                          direction=None, layer_count: int = 3):
    fo = _buildRegistryReportFunctionObjectNoWrite(key, region=region, patches=patches, fields=fields,
                                                   direction=direction, layer_count=layer_count)
    if key == 'exprField_celsius' and fo and fo.get('type') == 'coded':
        from PyFoam.Basics.DataStructures import Unparsed
        field = fo.get('_generated_field', 'TCelsius')
        fo = dict(fo)
        fo['codeWrite'] = Unparsed(
            '#{\n'
            f'        update_{fo["name"]}(mesh());\n'
            f'        mesh().lookupObject<volScalarField>("{field}").write();\n'
            '    #}')
    return fo


# REP-21: report keys v13 foamPostProcess cannot run.  fieldAverage::execute
# returns at once under foamPostProcess ("fieldAverage is not supported with the
# foamPostProcess utility", fieldAverage.C:462-466): it averages over a solver
# run, so it stays a solver-time monitor and is not offered as a report.
POST_PROCESS_UNSUPPORTED = {
    'fieldAverage': ('fieldAverage averages fields over a solver run; OpenFOAM 13 cannot run it '
                     'with foamPostProcess. Add it as a function-object monitor instead.'),
}
