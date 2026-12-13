# -*- coding: utf-8 -*-
"""CHEMKIN import workflow helpers (C3).

Qt-free glue between the CHEMKIN dialog params (stored by
SpeciesCombustionModelDB.getChemkinParams) and the ChemkinToFoam service, so the
command preview and source validation are unit-testable headlessly.
"""
from pathlib import Path

from foamflow.openfoam.chemkin_to_foam import ChemkinToFoam

# FA-RD-6: the stored species blocks are what physicalProperties is written
# from; chemkinToFoam's thermo output is import-only, left in the chemkin/
# staging folder (never constant/, never #included).
CONVERTED_THERMO_NAME = 'speciesThermo'


def build_chemkin_command(params: dict) -> str:
    """Return the chemkinToFoam command the generator will run, from dialog params."""
    chem = Path(params.get('chemFile', '')).name or 'chem.inp'
    thermo = Path(params.get('thermoFile', '')).name or 'therm.dat'
    transport = Path(params.get('transportFile', '')).name or 'transportProperties'
    # case_dir is irrelevant for build_command; use a placeholder.
    return ChemkinToFoam('.').build_command(
        chem, thermo, transport,
        params.get('generatedReactionsTarget', 'reactions'),
        CONVERTED_THERMO_NAME,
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
    if not params.get('generatedReactionsTarget'):
        issues.append('CHEMKIN generated reactions target file name must not be empty.')
    return issues


def render_chemkin_preview_html(params: dict) -> str:
    """Render the CHEMKIN command preview + validation as RichText HTML."""
    if not params.get('convertOnGenerate', False):
        return ('<i>Convert-on-generate is off — an existing '
                '<code>constant/reactions</code> will be used as-is.</i>')
    cmd = build_chemkin_command(params)
    html = ('<b>Will run on generate:</b><br><code>' + cmd + '</code>'
            '<br>Output: <code>constant/'
            + params.get('generatedReactionsTarget', 'reactions') + '</code>'
            '<br>The converted species thermo is left in <code>'
            + ChemkinToFoam.CHEMKIN_DIR_NAME + '/' + CONVERTED_THERMO_NAME
            + '</code> for <b>Import Thermo File...</b>; physicalProperties is '
            'written from the stored species.')
    issues = validate_chemkin_params(params)
    if issues:
        html += ('<br>⚠️ <b>Before generating:</b><ul>'
                 + ''.join(f'<li>{i}</li>' for i in issues) + '</ul>')
    return html
