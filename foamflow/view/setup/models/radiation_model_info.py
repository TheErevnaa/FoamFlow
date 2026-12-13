#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Guided per-model information for the Radiation dialog (R1).

Pure data + HTML rendering, with no Qt dependency so it can be unit tested
headlessly. Each radiation model "card" advertises:

  - required_fields:  initial (0/) fields the model needs
  - generated_files:  files FoamFlow writes / utilities the user must run
  - warnings:         static compatibility notes for the model

Live, state-dependent warnings (energy model off, wedge boundaries, missing
participating patches) are layered on top by the dialog via build_warnings().
"""
from __future__ import annotations

# Canonical model keys match RadiationModel values used by the dialog/ModelsDB.
_MODEL_INFO = {
    'off': {
        'title': 'Off — No radiation',
        'required_fields': [],
        'generated_files': [],
        'warnings': [],
    },
    'P1': {
        'title': 'P1 — Diffusion approximation',
        'required_fields': ['G'],
        'generated_files': ['constant/radiationProperties', '0/G'],
        'warnings': [
            'Best for optically thick media (τ > 3); diffuse surfaces only.',
        ],
    },
    'fvDOM': {
        'title': 'fvDOM — Discrete Ordinates Method',
        'required_fields': ['G', 'IDefault', 'ILambda (wide-band only)'],
        'generated_files': ['constant/radiationProperties', '0/IDefault',
                            '0/ILambda (wide-band only)'],
        'warnings': [
            'Solves the RTE in 4·nPhi·nTheta directions — cost scales with ray count.',
            'Wedge/empty boundaries are not supported by the ray model; use a slab/3D mesh.',
        ],
    },
    'viewFactor': {
        'title': 'viewFactor — Surface-to-surface',
        'required_fields': ['qr'],
        'generated_files': ['constant/radiationProperties', '0/qr',
                            'preprocessing: faceAgglomerate', 'preprocessing: viewFactorsGen'],
        'warnings': [
            'Requires participating wall patches flagged for view-factor exchange.',
            'faceAgglomerate and viewFactorsGen must run before the solver.',
        ],
    },
    'opaqueSolid': {
        'title': 'Opaque Solid (CHT solid regions)',
        'required_fields': [],
        'generated_files': ['constant/radiationProperties'],
        'warnings': [
            'For solid regions in conjugate heat transfer; no absorption/scatter/soot sub-models.',
        ],
    },
}


def get_radiation_model_info(model_key: str) -> dict:
    """Return the static info card for a model key (empty card if unknown)."""
    return _MODEL_INFO.get(model_key, {
        'title': model_key, 'required_fields': [], 'generated_files': [], 'warnings': [],
    })


def get_initial_fields(model_key: str) -> list:
    """Return just the generated initial (0/) fields the model writes.

    This is the subset of generated_files under the time directory, surfaced
    separately so callers can preview which radiation fields will be created.
    """
    files = get_radiation_model_info(model_key).get('generated_files', [])
    return [f for f in files if f.startswith('0/')]


def build_warnings(model_key: str, energy_on: bool, has_wedge: bool = False,
                   participating_patches: int = 0) -> list:
    """Combine static model warnings with live, state-dependent compatibility checks."""
    warnings = []
    if model_key == 'off':
        return warnings
    if not energy_on:
        warnings.append('Radiation requires the Energy model to be enabled '
                        '(source terms Sh/ST enter the energy equation).')
    if model_key == 'fvDOM' and has_wedge:
        warnings.append('fvDOM does not support wedge/empty boundaries present in this mesh.')
    if model_key == 'viewFactor' and participating_patches == 0:
        warnings.append('viewFactor needs at least one participating wall patch selected.')
    warnings.extend(get_radiation_model_info(model_key).get('warnings', []))
    return warnings


def render_radiation_model_html(model_key: str, energy_on: bool = True,
                                has_wedge: bool = False,
                                participating_patches: int = 0) -> str:
    """Render the guided card as RichText HTML for the dialog's info label."""
    info = get_radiation_model_info(model_key)
    if model_key == 'off' or not info['title']:
        return ''

    def _li(items):
        return ''.join(f'<li>{i}</li>' for i in items)

    parts = [f"<b>{info['title']}</b>"]
    fields = info.get('required_fields') or []
    if fields:
        parts.append(f"Required fields: <code>{', '.join(fields)}</code>")
    files = info.get('generated_files') or []
    if files:
        parts.append('Generated / required files:<ul>' + _li(files) + '</ul>')
    warnings = build_warnings(model_key, energy_on, has_wedge, participating_patches)
    if warnings:
        parts.append('⚠️ <b>Compatibility:</b><ul>' + _li(warnings) + '</ul>')
    return '<br>'.join(parts)
