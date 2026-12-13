#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""viewFactor preprocessing checklist + command/file preview (R3).

Pure data + HTML rendering (no Qt) so it can be unit tested headlessly.
Given the dialog's view-factor settings, produces the ordered list of OpenFOAM
preprocessing utilities the user must run before the solver, the files each
generates, and whether the step is active given the current toggles.
"""
from __future__ import annotations


def get_viewfactor_preprocessing_steps(settings: dict) -> list:
    """Return ordered preprocessing steps for surface-to-surface (viewFactor) radiation.

    settings keys (all optional):
      runFaceAgglomerate (bool), runViewFactorsGen (bool),
      reuseExisting (bool), dictMode ('auto'|'manual'), enabledPatches (str)

    Each step: {name, command, inputs, outputs, active(bool), note(str)}.
    """
    run_agglom = bool(settings.get('runFaceAgglomerate', False))
    run_vfgen = bool(settings.get('runViewFactorsGen', False))
    reuse = bool(settings.get('reuseExisting', False))
    dict_mode = settings.get('dictMode', 'auto')

    steps = []

    # 0. agglomeration dictionary (auto-written by FoamFlow unless manual)
    steps.append({
        'name': 'viewFactorsDict',
        'command': None,
        'inputs': [],
        'outputs': ['system/viewFactorsDict'],
        'active': dict_mode == 'auto',
        'note': ('Generated automatically by FoamFlow' if dict_mode == 'auto'
                 else 'Manual mode: provide system/viewFactorsDict yourself (it is not written)'),
    })

    # 1. faceAgglomerate -> coarse agglomeration map
    steps.append({
        'name': 'faceAgglomerate',
        'command': 'faceAgglomerate',
        'inputs': ['system/viewFactorsDict'],
        'outputs': ['constant/finalAgglom'],
        'active': run_agglom and not reuse,
        'note': ('Reusing existing constant/finalAgglom' if reuse
                 else 'Coarsens participating patch faces into agglomerates'),
    })

    # 2. viewFactorsGen -> view-factor matrix
    steps.append({
        'name': 'viewFactorsGen',
        'command': 'viewFactorsGen',
        'inputs': ['constant/finalAgglom'],
        'outputs': ['constant/F', 'constant/globalFaceFaces'],
        'active': run_vfgen,
        'note': 'Computes the surface-to-surface view-factor matrix',
    })

    return steps


def validate_viewfactor_settings(settings: dict) -> list:
    """Return blocking issues for a viewFactor preprocessing configuration."""
    issues = []
    patches = [p for p in str(settings.get('enabledPatches', '')).replace(',', ' ').split() if p]
    if not patches:
        issues.append('Select at least one participating wall patch for view-factor exchange.')
    if not settings.get('runViewFactorsGen', False) and not settings.get('reuseExisting', False):
        issues.append('viewFactorsGen must run (or reuse existing constant/F) before the solver.')
    if (settings.get('runViewFactorsGen', False)
            and not settings.get('runFaceAgglomerate', False)
            and not settings.get('reuseExisting', False)):
        issues.append('viewFactorsGen needs constant/finalAgglom: run faceAgglomerate or reuse existing.')
    return issues


def render_preprocessing_html(settings: dict) -> str:
    """Render the preprocessing checklist + command preview as RichText HTML."""
    steps = get_viewfactor_preprocessing_steps(settings)
    rows = []
    for s in steps:
        mark = '☑' if s['active'] else '☐'
        cmd = f" <code>{s['command']}</code>" if s['command'] else ''
        outs = ', '.join(s['outputs'])
        rows.append(f"<li>{mark} <b>{s['name']}</b>{cmd}"
                    f"<br><span>&rarr; {outs}</span>"
                    f"<br><i>{s['note']}</i></li>")
    html = '<b>viewFactor preprocessing:</b><ul>' + ''.join(rows) + '</ul>'

    issues = validate_viewfactor_settings(settings)
    if issues:
        html += ('⚠️ <b>Before running:</b><ul>'
                 + ''.join(f'<li>{i}</li>' for i in issues) + '</ul>')
    return html


# R-RES C2 (owner yes 2026-11-19): the warnings are the command's
# (radiation.py viewfactor_warnings, with the v13 rule of each), so the
# preprocessing checklist and models.radiation.check say the same thing.
_validateViewfactorSettingsLocal = validate_viewfactor_settings


def validate_viewfactor_settings(settings: dict) -> list:  # noqa: F811
    """Return blocking issues for a viewFactor preprocessing configuration."""
    from foamflow.commands.models_radiation.radiation import viewfactor_warnings
    return [w['message'] for w in viewfactor_warnings({
        'view_factor_enabled_patches': settings.get('enabledPatches', ''),
        'view_factor_run_view_factors_gen': settings.get('runViewFactorsGen', False),
        'view_factor_run_face_agglomerate': settings.get('runFaceAgglomerate', False),
        'view_factor_reuse_existing': settings.get('reuseExisting', False)})]
