# -*- coding: utf-8 -*-
"""The frozen operation table (API_CONTRACTS §4-§13, amended by DECISIONS D-3).

Each sub-API is one class in one module owned by one package.  The table
names, per sub-API, the module that hosts it, the owner package, every op id
with the public method name(s) that implement it, and the public non-op
members the contract defines (reference-slot registries, §3 of
PACKAGE_INTERFACES).  tests/test_w4_api_guard.py (G-API-5) checks a
REGISTERED sub-API against this table: every method exists, none is a stub,
and no undeclared public method exists (an op added without an amendment
fails).  An op is changed only through an integrator-approved amendment.

D-3 (2026-10-24): monitor rename is not offered -- MON-08 is removed, so the
monitors sub-API has 12 ops and the total is 136 (contract table §13: 137).

Build CS (2026-11-13): the cell_selections sub-API adds CSL-01..15; the total is 151.
"""
from __future__ import annotations

RESULTS = 'results'
SETUP = 'setup'

OP_TABLE = {
    RESULTS: {
        'context': {
            'module': 'foamflow.services.results_api.context', 'owner': 'API',
            'ops': {
                'CTX-01': ('bind', 'rebind'), 'CTX-02': ('snapshot',), 'CTX-03': ('times',),
                'CTX-04': ('resolve_time',), 'CTX-05': ('regions',), 'CTX-06': ('fields',),
                'CTX-07': ('patches',), 'CTX-08': ('cell_zones',), 'CTX-09': ('clouds',),
                'CTX-10': ('selection',), 'CTX-11': ('refresh',),
            },
            'extra_public': (),
        },
        'reports': {
            'module': 'foamflow.services.results_api.reports', 'owner': 'REP',
            'ops': {
                'REP-01': ('kinds',), 'REP-02': ('list',), 'REP-03': ('get',), 'REP-04': ('validate',),
                'REP-05': ('plan',), 'REP-06': ('create',), 'REP-07': ('set',), 'REP-08': ('rename',),
                'REP-09': ('duplicate',), 'REP-10': ('remove',), 'REP-11': ('compute',),
                'REP-12': ('export',), 'REP-13': ('fo_report_create',), 'REP-14': ('fo_report_set',),
                'REP-15': ('references',),
            },
            'extra_public': (),
        },
        'scaffolds': {
            'module': 'foamflow.services.results_api.scaffolds', 'owner': 'SCF',
            'ops': {
                'SCF-01': ('kinds',), 'SCF-02': ('list',), 'SCF-03': ('get',), 'SCF-04': ('validate',),
                'SCF-05': ('construct_plane',), 'SCF-06': ('create',), 'SCF-07': ('set',),
                'SCF-08': ('rename',), 'SCF-09': ('duplicate',), 'SCF-10': ('remove',),
                'SCF-11': ('references',), 'SCF-12': ('sample',), 'SCF-13': ('plan_function_object',),
                'SCF-14': ('snap_point',),
            },
            'extra_public': ('register_reference_slot', 'detach_slot'),
        },
        'cell_selections': {
            'module': 'foamflow.services.results_api.cell_selections', 'owner': 'CSL',
            'ops': {
                'CSL-01': ('condition_sources',), 'CSL-02': ('list',), 'CSL-03': ('get',),
                'CSL-04': ('validate',), 'CSL-05': ('create',), 'CSL-06': ('set',), 'CSL-07': ('rename',),
                'CSL-08': ('duplicate',), 'CSL-09': ('remove',), 'CSL-10': ('references',),
                'CSL-11': ('evaluate',), 'CSL-12': ('report',), 'CSL-13': ('export_cells',),
                'CSL-14': ('export_quantities',), 'CSL-15': ('describe',),
            },
            'extra_public': (),
        },
        'graphics': {
            'module': 'foamflow.services.results_api.graphics', 'owner': 'GFX',
            'ops': {
                'GFX-01': ('kinds',), 'GFX-02': ('list',), 'GFX-03': ('get',), 'GFX-04': ('validate',),
                'GFX-05': ('create',), 'GFX-06': ('set',), 'GFX-07': ('rename',), 'GFX-08': ('duplicate',),
                'GFX-09': ('remove',), 'GFX-10': ('add_display_item',), 'GFX-11': ('set_display_item',),
                'GFX-12': ('remove_display_item',), 'GFX-13': ('set_time',),
                'GFX-14': ('set_particle_options',), 'GFX-15': ('value_range',),
                'GFX-16': ('particle_frames',), 'GFX-17': ('inspect_effect',), 'GFX-18': ('render',),
                'GFX-19': ('probe',),
            },
            'extra_public': (),
        },
        'media': {
            'module': 'foamflow.services.results_api.media', 'owner': 'GFX',
            'ops': {
                'MED-01': ('formats',), 'MED-02': ('list',), 'MED-03': ('get',),
                'MED-04': ('validate_screenshot',), 'MED-05': ('validate_video',),
                'MED-06': ('screenshot',), 'MED-07': ('record_video',), 'MED-08': ('rename',),
                'MED-09': ('remove',), 'MED-10': ('recipes', 'recipe'), 'MED-11': ('save_recipe',),
                'MED-12': ('apply_recipe',), 'MED-13': ('decode',),
            },
            'extra_public': (),
        },
        'monitors': {
            'module': 'foamflow.services.results_api.monitors', 'owner': 'MON-EXPR',
            'ops': {
                'MON-01': ('kinds',), 'MON-02': ('list',), 'MON-03': ('get',), 'MON-04': ('validate',),
                'MON-05': ('plan',), 'MON-06': ('create',), 'MON-07': ('set',),
                # MON-08 rename: removed by D-3 (W4_NOT_APPLICABLE, monitor-rename-not-offered)
                'MON-09': ('duplicate',), 'MON-10': ('remove',), 'MON-11': ('set_enabled',),
                'MON-12': ('set_show_chart',), 'MON-13': ('read_series',),
            },
            'extra_public': (),
        },
        'expressions': {
            'module': 'foamflow.services.results_api.expressions', 'owner': 'MON-EXPR',
            'ops': {
                'EXP-01': ('grammar',), 'EXP-02': ('symbols',), 'EXP-03': ('list',), 'EXP-04': ('get',),
                'EXP-05': ('validate',), 'EXP-06': ('create',), 'EXP-07': ('set',), 'EXP-08': ('rename',),
                'EXP-09': ('rename_output',), 'EXP-10': ('remove',), 'EXP-11': ('references',),
                'EXP-12': ('dependency_graph',), 'EXP-13': ('plan',), 'EXP-14': ('define_function',),
                'EXP-15': ('set_function',), 'EXP-16': ('remove_function',),
                'EXP-17': ('functions', 'function'), 'EXP-18': ('evaluate',), 'EXP-19': ('materialize',),
            },
            'extra_public': ('register_reference_slot', 'detach_slot'),
        },
        'plots': {
            'module': 'foamflow.services.results_api.plots', 'owner': 'PLOT',
            'ops': {
                'PLT-01': ('kinds',), 'PLT-02': ('list',), 'PLT-03': ('get',), 'PLT-04': ('validate',),
                'PLT-05': ('create',), 'PLT-06': ('set',), 'PLT-07': ('rename',), 'PLT-08': ('duplicate',),
                'PLT-09': ('remove',), 'PLT-10': ('series_options',), 'PLT-11': ('build_data',),
                'PLT-12': ('transform',), 'PLT-13': ('export_data',), 'PLT-14': ('export_image',),
                'PLT-15': ('plan_function_object',), 'PLT-16': ('attach_function_object',),
                'PLT-17': ('import_curve',),
            },
            'extra_public': (),
        },
    },
    SETUP: {
        'fields': {
            'module': 'foamflow.services.setup_api.fields', 'owner': 'SETUP',
            'ops': {
                'SET-01': ('fields',), 'SET-02': ('get',), 'SET-03': ('validate',), 'SET-04': ('set',),
                'SET-05': ('offered_boundary_types',), 'SET-06': ('view_factor_patch_types',),
            },
            'extra_public': (),
        },
        'boundary_expressions': {
            'module': 'foamflow.services.setup_api.boundary_expressions', 'owner': 'BC',
            'ops': {
                'BCX-01': ('targets',), 'BCX-02': ('patch_symbols',), 'BCX-03': ('validate',),
                'BCX-04': ('plan',), 'BCX-05': ('bind',), 'BCX-06': ('get_binding',),
                'BCX-07': ('list_bindings',), 'BCX-08': ('unbind',), 'BCX-09': ('compile_check',),
                'BCX-10': ('evaluate_patch',),
            },
            'extra_public': (),
        },
    },
}

# §13 op counts after D-3.  The guard recomputes them from OP_TABLE.
FROZEN_OP_COUNTS = {
    'context': 11, 'reports': 15, 'scaffolds': 14, 'graphics': 19, 'media': 13,
    'monitors': 12, 'expressions': 19, 'plots': 17, 'fields': 6, 'boundary_expressions': 10,
    'cell_selections': 15,
}
FROZEN_OP_TOTAL = 151
REMOVED_OPS = {'MON-08': 'D-3 monitor-rename-not-offered'}


def spec(facade: str, name: str) -> dict:
    return OP_TABLE[facade][name]


def methods(facade: str, name: str) -> tuple:
    """Every public method name the table requires of one sub-API."""
    out = []
    for names in OP_TABLE[facade][name]['ops'].values():
        out.extend(names)
    return tuple(out)


# Step 4 S4 (2026-11-20; APP_FAULTS G-S2): the Setup writes the solver reads, refused
# while it runs (busy, reason solver_running), as setup.boundary_expressions.bind_binding
# already is; foamflow/commands/results_schemas registers it.  Appended: the table above
# is register-cited and guarded (G-API-5); it is unchanged.  (What each operation does
# lives in foamflow/commands/adapters/results_descriptions.py.)
REFUSED_WHILE_SOLVER_RUNS = frozenset({'setup.fields.set', 'setup.boundary_expressions.bind',
                                       'setup.boundary_expressions.unbind'})
