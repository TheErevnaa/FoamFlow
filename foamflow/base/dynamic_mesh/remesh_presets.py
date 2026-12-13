"""Fast / Balanced / Accurate presets of the moving-body remeshing settings (WP8.2).

A preset is only a documented group of values the panel writes into its controls in one click. Nothing about the
preset is stored: the saved project holds the individual settings (so every setting still round-trips through
CoreDB, the case file and remeshDict, and an edit made after a preset is simply the new value). The panel shows
the preset a set of values matches, or "Custom".

Every value has a source. The trade a preset makes is the cost of one event against how early and how strictly a
bad mesh is caught; it never touches the physics settings (volume policy, mapping, compressible transfer) and
never touches the body, the zones or the sizing, which belong to the case.

Sources (planning/remesh_p0/PHASE7_VALIDATION.md and the wave-1 reports in FoamFlow_V1.0/_logs):

* ``check_interval_steps`` - Fast 50: B02 (Blackburn and Henderson, mesh only) ran 50-step chunks with the
  look-ahead horizon equal to the interval (D11, a16426e6): 17 events, all accepted at the first attempt, worst
  non-orthogonality 50.0, skewness 2.36 (PHASE7_VALIDATION B02 row; ``remesh_validation/cases/b02/run_b02.py``
  ``--chunk`` default 50; the trigger's check interval is the chunk length, ``steps.py`` ``chunk_steps or
  t.check_interval_steps``). Balanced 10: the shipped default (``TriggerSettings``); the benchmarks ran their own
  chunks (B01 25, ``run_b01.py``), so Balanced is the default, not a benchmark setting. Accurate 5: the 5-step
  chunks of the WSL end-to-end tests (``tests/test_remesh_guirun_wsl.py``, ``test_remesh_2d_wsl.py``,
  ``test_remesh_driver_e2e_wsl.py``), which ran events to the end of their cases.
* ``check_mesh_every_step`` - Accurate True: B02's acceptance run checked the mesh at every step (PHASE7_VALIDATION,
  "movingMesh, rigidBodyMotion test, checkMesh every step"); Fast and Balanced keep the default False.
* ``window_release_distance`` - Fast 3 outerDistances: the value the windows package proposed in its report
  (_logs/REPORT_windows.md, "suggest 3"); it bounds the growth of the rebuilt window, which is what costs time in
  a long run (B01 3D cell growth 7.2x -> 2.65x over 13 events with the sizing-bounded rebuild, merge 32caa321).
  Balanced and Accurate 3 (the default, same as Fast): the release is on in all three presets.
* ``max_continuity_error`` - Accurate 1e-6: ten times tighter than the default 1e-5, which was set from the B01 / B02
  restart chunks (worst healthy 1.6e-8, start-up chunks 5.5e-8, _logs/REPORT_gates.md), so the tighter limit is
  still 18 times above the worst healthy chunk measured. Fast and Balanced: the default 1e-5.

What was NOT measured: no benchmark was run per preset as a group. The values are individually grounded in runs
that passed; the combined timing and accuracy of each preset is an open item (REPORT_product.md).
"""
from __future__ import annotations

from dataclasses import dataclass

#: (key in the preset tables, where the value lives on RemeshSettings)
PRESET_KEYS = ('check_interval_steps', 'check_mesh_every_step', 'window_release_distance', 'max_continuity_error')

_DEFAULTS = {'check_interval_steps': 10, 'check_mesh_every_step': False,
             'window_release_distance': 3.0, 'max_continuity_error': 1e-5}


@dataclass(frozen=True)
class Preset:
    key: str
    label: str
    summary: str
    values: dict


PRESETS = {
    'fast': Preset('fast', 'Fast',
                   'Checks the mesh every 50 steps and releases the fine trail behind the body beyond 3 outer '
                   'distances, so each event rebuilds less. A bad mesh is caught later.',
                   {**_DEFAULTS, 'check_interval_steps': 50, 'window_release_distance': 3.0}),
    'balanced': Preset('balanced', 'Balanced',
                       'The shipped defaults: a mesh check every 10 steps, the fine trail released beyond 3 outer distances, the continuity '
                       'gate at 1e-5.',
                       dict(_DEFAULTS)),
    'accurate': Preset('accurate', 'Accurate',
                       'Checks the mesh at every step, tests the trigger every 5 steps and gates the restart '
                       'at a continuity error of 1e-6. Slower, catches a bad mesh and a poor transfer sooner.',
                       {**_DEFAULTS, 'check_interval_steps': 5, 'check_mesh_every_step': True,
                        'max_continuity_error': 1e-6}),
}
ORDER = ('fast', 'balanced', 'accurate')


def values_of(settings) -> dict:
    """The preset-controlled values of a ``RemeshSettings``."""
    return {'check_interval_steps': settings.trigger.check_interval_steps,
            'check_mesh_every_step': bool(settings.check_mesh_every_step),
            'window_release_distance': float(settings.window_release_distance),
            'max_continuity_error': float(settings.recovery.max_continuity_error)}


def apply_to_settings(settings, key: str):
    """Write preset ``key`` into ``settings`` (headless twin of the panel's one-click apply); returns ``settings``."""
    v = PRESETS[key].values
    settings.trigger.check_interval_steps = int(v['check_interval_steps'])
    settings.check_mesh_every_step = bool(v['check_mesh_every_step'])
    settings.window_release_distance = float(v['window_release_distance'])
    settings.recovery.max_continuity_error = float(v['max_continuity_error'])
    return settings


def match(values: dict) -> str:
    """Key of the preset whose values equal ``values`` exactly, else '' (Custom)."""
    for key in ORDER:
        p = PRESETS[key].values
        if all(_same(values.get(k), p[k]) for k in PRESET_KEYS):
            return key
    return ''


def _same(a, b) -> bool:
    if isinstance(b, bool) or isinstance(a, bool):
        return bool(a) == bool(b)
    try:
        return abs(float(a) - float(b)) <= 1e-12 * max(1.0, abs(float(b)))
    except (TypeError, ValueError):
        return False
