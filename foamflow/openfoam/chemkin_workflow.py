# -*- coding: utf-8 -*-
"""CHEMKIN import workflow helpers (C3).

Qt-free glue between the CHEMKIN dialog params (stored by
SpeciesCombustionModelDB.getChemkinParams) and the ChemkinToFoam service, so the
command preview and source validation are unit-testable headlessly.
"""
from pathlib import Path

from foamflow.openfoam.chemkin_to_foam import ChemkinToFoam


def build_chemkin_command(params: dict) -> str:
    """Return the chemkinToFoam command the generator will run, from dialog params."""
    chem = Path(params.get('chemFile', '')).name or 'chem.inp'
    thermo = Path(params.get('thermoFile', '')).name or 'therm.dat'
    transport = Path(params.get('transportFile', '')).name or 'transportProperties'
    # case_dir is irrelevant for build_command; use a placeholder.
    return ChemkinToFoam('.').build_command(
        chem, thermo, transport,
        params.get('generatedReactionsTarget', 'reactions'),
        params.get('generatedThermoTarget', 'speciesThermo'),
    )


def validate_chemkin_params(params: dict) -> list:
    """Return blocking issues for a CHEMKIN import configuration."""
    issues = []
    if not params.get('convertOnGenerate', False):
        return issues  # nothing to validate if conversion is off
    issues.extend(ChemkinToFoam('.').validate_sources(
        params.get('chemFile', ''),
        params.get('thermoFile', ''),
        params.get('transportFile', ''),
    ))
    for key, label in (('generatedReactionsTarget', 'reactions'),
                       ('generatedThermoTarget', 'thermo')):
        if not params.get(key):
            issues.append(f'CHEMKIN generated {label} target file name must not be empty.')
    return issues


def render_chemkin_preview_html(params: dict) -> str:
    """Render the CHEMKIN command preview + validation as RichText HTML."""
    if not params.get('convertOnGenerate', False):
        return ('<i>Convert-on-generate is off — existing '
                '<code>constant/reactions</code> / <code>constant/speciesThermo</code> '
                'will be used as-is.</i>')
    cmd = build_chemkin_command(params)
    html = ('<b>Will run on generate:</b><br><code>' + cmd + '</code>'
            '<br>Outputs: <code>constant/'
            + params.get('generatedReactionsTarget', 'reactions')
            + '</code>, <code>constant/'
            + params.get('generatedThermoTarget', 'speciesThermo') + '</code>')
    issues = validate_chemkin_params(params)
    if issues:
        html += ('<br>⚠️ <b>Before generating:</b><ul>'
                 + ''.join(f'<li>{i}</li>' for i in issues) + '</ul>')
    return html
