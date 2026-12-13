#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""The Advanced group of moving-body remeshing (FA-A76-3, -8 .. -13, FA-A77-8, -9; user decision D10, 14 Nov 2026).

The remesh pipeline used these values as internal constants (time-outs, run and recovery constants, mesher settings,
the relaxation switch, the trigger tightening factor). Each one is now a setting with today's constant as its default,
so a project that never opens the group runs exactly as before. ``ROWS`` is the one table: the settings model
(``RemeshAdvanced``, stored as the optional ``advanced`` element of ``/dynamicMesh/remesh`` and the ``advanced``
group of ``system/remeshDict``), the GUI group (``remesh_advanced_panel.py``) and the remeshDict reader all read it.
Which pipeline object takes each value is said in ``steps.ADVANCED_BACKEND_MAP``.

Remeshing is FoamFlow's own feature (no OpenFOAM 13 counterpart). The mesher rows are snappyHexMesh entries; their
defaults are the values the remesh backend wrote before (OpenFOAM 13 ``etc/caseDicts/mesh/generation/
snappyHexMeshDict.cfg`` and ``meshQualityDict.cfg`` hold the same keys).
"""
from __future__ import annotations

from dataclasses import dataclass, field, make_dataclass
from enum import Enum
from typing import Optional

from foamflow.coredb.libdb import E, nsmap


class FeatureSnap(Enum):
    """snappyHexMesh ``explicitFeatureSnap``: automatic (on when the boundary has sharp edges, today's rule), on, off."""
    AUTO = 'auto'
    ON   = 'on'
    OFF  = 'off'


class CornerKinds(Enum):
    """Which stair corners of the window interface the corners-only refinement boxes (``corner_refine.py``)."""
    BOTH    = 'both'
    CONVEX  = 'convex'
    CONCAVE = 'concave'


FEATURE_SNAP_LABELS = {FeatureSnap.AUTO: 'Automatic (on with sharp edges)', FeatureSnap.ON: 'On', FeatureSnap.OFF: 'Off'}
CORNER_KINDS_LABELS = {CornerKinds.BOTH: 'Convex and concave', CornerKinds.CONVEX: 'Convex only',
                       CornerKinds.CONCAVE: 'Concave only'}
CORNER_KINDS_TEXT = {CornerKinds.BOTH: 'convex,concave', CornerKinds.CONVEX: 'convex', CornerKinds.CONCAVE: 'concave'}


@dataclass(frozen=True)
class Row:
    attr: str           # RemeshAdvanced attribute
    section: str        # sub-heading key (SECTIONS)
    tag: str            # XML child and remeshDict key (unique over the group)
    kind: object        # 'int' | 'float' | 'bool' | 'str' | an Enum class
    default: object     # today's constant
    label: str
    tip: str
    lo: float = 0.0
    hi: float = 1e9
    decimals: Optional[int] = None    # None: integer spin box
    unit: str = ''


#: sub-headings, in display order
SECTIONS = (
    ('trigger',    'When to remesh'),
    ('run',        'Run and recovery'),
    ('timeouts',   'Time-outs'),
    ('growth',     'Automatic window growth'),
    ('quality',    'Mesher: snappyHexMesh quality controls'),
    ('snap',       'Mesher: castellation, snapping and features'),
    ('layers',     'Mesher: body layer controls'),
    ('interior',   'Mesher: interior refinement and corners'),
    ('acceptance', 'Acceptance checks'),
)

ROWS = (
    # ---- When to remesh (FA-A76-8, FA-A76-3)
    Row('window_edge_cells', 'trigger', 'windowEdgeDistanceCells', 'float', 2.0, "Window edge distance (cells)",
        "After the first event: remesh when a moving body comes closer than this many cells to the edge of its window.",
        0.0, 1000.0, 3, 'cells'),
    Row('tighten_per_halving', 'trigger', 'tightenPerHalving', 'float', 0.8, "Threshold tightening per time-step halving",
        "After an event accepted with n time-step halvings, the trigger thresholds (non-orthogonality, skewness, volume "
        "ratio, window edge distance) are multiplied by this factor to the power n for the rest of the run. 1 keeps the "
        "thresholds as set.", 0.01, 1.0, 3),
    Row('min_chunks_between_events', 'trigger', 'minChunksBetweenEvents', 'int', 1, "Minimum chunks between events",
        "Solver chunks that must pass after an event before the next event may start.", 0, 1000000, None, 'chunks'),
    # ---- Run and recovery (FA-A76-9, FA-A77-9)
    Row('restart_steps', 'run', 'restartSteps', 'int', 3, "Restart test length (steps)",
        "Time steps of the short restart test run on each candidate mesh before it is accepted. 0 switches the test off.",
        0, 1000, None, 'steps'),
    Row('restart_blowup_factor', 'run', 'restartBlowupFactor', 'float', 10.0, "Restart test blow-up factor",
        "The restart test fails when the largest velocity grows above this factor times the larger of the velocity before "
        "the event and U_ref.", 1.001, 1e6, 3, 'x'),
    Row('post_remesh_correctors', 'run', 'postRemeshCorrectors', 'int', 2, "Pressure correctors after an event",
        "The first chunk after an event runs with at least this many PIMPLE nCorrectors (the case's own value when higher).",
        0, 100, None),
    Row('post_accept_chunks', 'run', 'postAcceptChunks', 'int', 3, "Chunks in which a failure undoes the event",
        "A solver failure within this many chunks after an accepted event undoes the event and retries it.",
        0, 1000, None, 'chunks'),
    Row('max_events', 'run', 'maxEvents', 'int', 1000, "Maximum events per run",
        "The run stops after this many remesh events.", 1, 1000000000, None),
    Row('transfer_fallbacks', 'run', 'transferFallbacks', 'bool', True,
        "Retry the transfer with inverse-distance, then cell-point sampling",
        "When the transfer with the chosen sampling leaves the field bounds, the event retries with inverse-distance and "
        "then cell-point sampling. Off: only the chosen sampling is tried."),
    Row('window_growth_step', 'run', 'windowGrowthStep', 'float', 1.5, "Window growth step (x)",
        "Each recovery step grows the window by this factor, up to the window growth limit of the Recovery tab.",
        1.01, 100.0, 3, 'x'),
    Row('max_strategies', 'run', 'maxStrategies', 'int', 3, "Mesher strategies per event",
        "How many mesher strategies (default, finer interfaces, finer background, relaxed quality) an event may try.",
        1, 5, None),
    Row('allow_relaxation_change', 'run', 'allowRelaxationChange', 'bool', True,
        "Lower accelerationRelaxation on a diverging chunk",
        "When the fluid-body coupling of a chunk diverges, lower accelerationRelaxation in constant/dynamicMeshDict once "
        "to the value the iteration says is stable, before the time step is halved. Off: the rigid-body value you set is "
        "never changed and the time step is halved at once."),
    Row('min_relaxation', 'run', 'minRelaxation', 'float', 0.05, "Lowest accelerationRelaxation",
        "The automatic change never sets accelerationRelaxation below this value.", 0.001, 1.0, 3),
    # ---- Time-outs (FA-A76-10)
    Row('solver_timeout', 'timeouts', 'solverTimeout', 'float', 3600.0, "Solver chunk time-out (s)",
        "Wall-clock limit of one solver chunk; a chunk that runs longer is stopped and counts as a failure.",
        1.0, 1e7, 2, 's'),  # RV-MESH-4: float seconds kept
    Row('checkmesh_timeout', 'timeouts', 'checkMeshTimeout', 'float', 600.0, "checkMesh time-out (s)",
        "Wall-clock limit of each checkMesh run of the pipeline.", 1.0, 1e7, 2, 's'),
    Row('ncc_timeout', 'timeouts', 'nccTimeout', 'float', 900.0, "Stitching time-out (s)",
        "Wall-clock limit of createNonConformalCouples (stitching the rebuilt window to the retained mesh).",
        1.0, 1e7, 2, 's'),
    Row('snappy_timeout', 'timeouts', 'snappyTimeout', 'float', 1800.0, "snappyHexMesh time-out (s)",
        "Wall-clock limit of snappyHexMesh and surfaceFeatures for one rebuild.", 30.0, 1e7, 2, 's'),
    # ---- Automatic window growth (FA-A76-12)
    Row('grow_window', 'growth', 'growWindow', 'bool', True, "Grow the window as the body moves",
        "A later event takes a larger window when the body has come close to the window edge. Separate from the "
        "recovery window growth limit."),
    Row('grow_trigger', 'growth', 'growTrigger', 'float', 1.25, "Growth trigger (outerDistances)",
        "The window grows when the body is closer than this many outerDistances to its edge.", 0.0, 100.0, 3),
    Row('grow_target', 'growth', 'growTarget', 'float', 2.0, "Growth target (outerDistances)",
        "A grown window takes every retained cell within this many outerDistances of the body.", 0.0, 100.0, 3),
    Row('grow_through_walls', 'growth', 'growThroughWalls', 'bool', True, "Grow through far walls without layers",
        "A grown window may take the cells of a wall far from the body that carries no prism layers. Off keeps every "
        "wall out of the window."),
    # ---- Mesher: meshQualityControls (FA-A76-11)
    Row('max_concave', 'quality', 'maxConcave', 'float', 80.0, "maxConcave (deg)",
        "snappyHexMesh meshQualityControls maxConcave.", 0.0, 180.0, 2, 'deg'),
    Row('min_vol', 'quality', 'minVol', 'float', 1e-13, "minVol", "snappyHexMesh meshQualityControls minVol.",
        -1e30, 1.0, 40),
    Row('min_tet_quality', 'quality', 'minTetQuality', 'float', 1e-15, "minTetQuality",
        "snappyHexMesh meshQualityControls minTetQuality.", -1e30, 1.0, 40),
    Row('min_twist', 'quality', 'minTwist', 'float', 0.02, "minTwist", "snappyHexMesh meshQualityControls minTwist.",
        -1.0, 1.0, 6),
    Row('min_determinant', 'quality', 'minDeterminant', 'float', 0.001, "minDeterminant",
        "snappyHexMesh meshQualityControls minDeterminant.", -1.0, 1.0, 6),
    Row('min_face_weight', 'quality', 'minFaceWeight', 'float', 0.05, "minFaceWeight",
        "snappyHexMesh meshQualityControls minFaceWeight.", 0.0, 0.5, 6),
    Row('min_vol_ratio', 'quality', 'minVolRatio', 'float', 0.01, "minVolRatio",
        "snappyHexMesh meshQualityControls minVolRatio.", 0.0, 1.0, 6),
    Row('n_smooth_scale', 'quality', 'nSmoothScale', 'int', 4, "nSmoothScale",
        "snappyHexMesh meshQualityControls nSmoothScale.", 0, 100, None),
    Row('error_reduction', 'quality', 'errorReduction', 'float', 0.75, "errorReduction",
        "snappyHexMesh meshQualityControls errorReduction.", 0.0, 1.0, 4),
    # ---- Mesher: castellation, snapping and features (FA-A76-11)
    Row('n_cells_between_levels', 'snap', 'nCellsBetweenLevels', 'int', 1, "nCellsBetweenLevels",
        "snappyHexMesh castellatedMeshControls nCellsBetweenLevels.", 1, 100, None),
    Row('snap_tolerance', 'snap', 'tolerance', 'float', 2.0, "Snap tolerance", "snappyHexMesh snapControls tolerance.",
        0.01, 100.0, 3),
    Row('n_solve_iter', 'snap', 'nSolveIter', 'int', 30, "nSolveIter", "snappyHexMesh snapControls nSolveIter.",
        0, 10000, None),
    Row('n_relax_iter', 'snap', 'nRelaxIter', 'int', 5, "nRelaxIter", "snappyHexMesh snapControls nRelaxIter.",
        0, 1000, None),
    Row('n_smooth_patch', 'snap', 'nSmoothPatch', 'int', 3, "nSmoothPatch", "snappyHexMesh snapControls nSmoothPatch.",
        0, 1000, None),
    Row('n_feature_snap_iter', 'snap', 'nFeatureSnapIter', 'int', 10, "nFeatureSnapIter",
        "snappyHexMesh snapControls nFeatureSnapIter (the finer-interface strategy raises it to 25).", 0, 1000, None),
    Row('resolve_feature_angle', 'snap', 'resolveFeatureAngle', 'float', 30.0, "resolveFeatureAngle (deg)",
        "snappyHexMesh castellatedMeshControls resolveFeatureAngle.", 0.0, 180.0, 2, 'deg'),
    Row('feature_angle', 'snap', 'featureAngle', 'float', 150.0, "Feature edge included angle (deg)",
        "surfaceFeatures includedAngle of the interface surfaces.", 0.0, 180.0, 2, 'deg'),
    Row('explicit_feature_snap', 'snap', 'explicitFeatureSnap', FeatureSnap, FeatureSnap.AUTO, "explicitFeatureSnap",
        "snappyHexMesh snapControls explicitFeatureSnap. Automatic: on when the region boundary has sharp edges."),
    # ---- Mesher: body layer controls, snappy addLayersControls (FA-A76-11)
    Row('layer_n_grow', 'layers', 'layerNGrow', 'int', 0, "nGrow", "snappyHexMesh addLayersControls nGrow.", 0, 100, None),
    Row('layer_feature_angle', 'layers', 'layerFeatureAngle', 'float', 130.0, "featureAngle (deg)",
        "snappyHexMesh addLayersControls featureAngle.", 0.0, 180.0, 2, 'deg'),
    Row('layer_max_face_thickness_ratio', 'layers', 'layerMaxFaceThicknessRatio', 'float', 0.5,
        "maxFaceThicknessRatio", "snappyHexMesh addLayersControls maxFaceThicknessRatio.", 0.0, 100.0, 3),
    Row('layer_n_smooth_surface_normals', 'layers', 'layerNSmoothSurfaceNormals', 'int', 1, "nSmoothSurfaceNormals",
        "snappyHexMesh addLayersControls nSmoothSurfaceNormals.", 0, 1000, None),
    Row('layer_n_smooth_thickness', 'layers', 'layerNSmoothThickness', 'int', 10, "nSmoothThickness",
        "snappyHexMesh addLayersControls nSmoothThickness.", 0, 1000, None),
    Row('layer_min_medial_axis_angle', 'layers', 'layerMinMedialAxisAngle', 'float', 90.0, "minMedialAxisAngle (deg)",
        "snappyHexMesh addLayersControls minMedialAxisAngle.", 0.0, 180.0, 2, 'deg'),
    Row('layer_max_thickness_to_medial_ratio', 'layers', 'layerMaxThicknessToMedialRatio', 'float', 0.3,
        "maxThicknessToMedialRatio", "snappyHexMesh addLayersControls maxThicknessToMedialRatio.", 0.0, 10.0, 3),
    Row('layer_n_smooth_normals', 'layers', 'layerNSmoothNormals', 'int', 3, "nSmoothNormals",
        "snappyHexMesh addLayersControls nSmoothNormals.", 0, 1000, None),
    Row('layer_slip_feature_angle', 'layers', 'layerSlipFeatureAngle', 'float', 30.0, "slipFeatureAngle (deg)",
        "snappyHexMesh addLayersControls slipFeatureAngle.", 0.0, 180.0, 2, 'deg'),
    Row('layer_n_relax_iter', 'layers', 'layerNRelaxIter', 'int', 5, "nRelaxIter",
        "snappyHexMesh addLayersControls nRelaxIter.", 0, 1000, None),
    Row('layer_n_buffer_cells_no_extrude', 'layers', 'layerNBufferCellsNoExtrude', 'int', 0, "nBufferCellsNoExtrude",
        "snappyHexMesh addLayersControls nBufferCellsNoExtrude.", 0, 1000, None),
    Row('layer_n_layer_iter', 'layers', 'layerNLayerIter', 'int', 50, "nLayerIter",
        "snappyHexMesh addLayersControls nLayerIter.", 0, 10000, None),
    Row('layer_n_relaxed_iter', 'layers', 'layerNRelaxedIter', 'int', 20, "nRelaxedIter",
        "snappyHexMesh addLayersControls nRelaxedIter.", 0, 10000, None),
    Row('layer_relaxed_max_non_ortho', 'layers', 'layerRelaxedMaxNonOrtho', 'float', 75.0, "relaxed maxNonOrtho (deg)",
        "snappyHexMesh addLayersControls relaxed { maxNonOrtho }.", 0.0, 180.0, 2, 'deg'),
    # ---- Mesher: interior refinement and corners (FA-A76-11)
    Row('interior_box_cap', 'interior', 'interiorBoxCap', 'int', 32, "Interior boxes per level",
        "At most this many refinement boxes per level keep the old window's fine interior.", 0, 100000, None),
    Row('interior_cell_budget_factor', 'interior', 'interiorCellBudgetFactor', 'float', 3.0, "Interior cell budget (x)",
        "The cells the interior boxes add stay within this factor times the old window's cells. 0: no budget.",
        0.0, 1000.0, 3, 'x'),
    Row('interior_budget_3d', 'interior', 'interiorBudget3D', 'float', 1.0, "Interior cell budget cap in 3D (x)",
        "In 3D the interior cell budget above is capped at this factor.", 0.0, 1000.0, 3, 'x'),
    Row('interior_level_headroom', 'interior', 'interiorLevelHeadroom', 'int', 2, "Interior level headroom (levels)",
        "No interior box is finer than the finest interface or surface level plus this many levels.", 0, 20, None),
    Row('corner_kinds', 'interior', 'cornerKinds', CornerKinds, CornerKinds.BOTH, "Corners refined",
        "Which stair corners the corners-only interface refinement boxes (Window and sizing: refine only the corners)."),
    Row('corner_half', 'interior', 'cornerHalfWidth', 'float', 1.5, "Corner box half-width (cells)",
        "Half-width of each corner box, in cells of the corner's level.", 0.01, 100.0, 3, 'cells'),
    Row('corner_angle', 'interior', 'cornerAngle', 'float', 30.0, "Corner angle (deg)",
        "An interface edge counts as a corner when its faces turn by more than this angle.", 0.0, 180.0, 2, 'deg'),
    # ---- Acceptance checks (FA-A76-13, FA-A77-8)
    Row('sliver_fraction', 'acceptance', 'sliverVolumeFraction', 'float', 1e-3, "Sliver cell volume fraction",
        "3D: a candidate whose smallest cell volume is below this fraction of the smallest target cell size cubed is "
        "rejected (slivers pass checkMesh but the solver diverges on them).", 0.0, 1.0, 12),
    Row('check_all_geometry', 'acceptance', 'checkAllGeometry', 'bool', False, "Run checkMesh -allGeometry",
        "Run the pipeline's checkMesh with -allGeometry (more checks, slower)."),
    Row('layer_coverage_min', 'acceptance', 'layerCoverageMin', 'float', 0.9, "Rebuilt layer coverage (fraction)",
        "Rebuilt body layers: an event is rejected when less than this share of the body wall carries layers.",
        0.0, 1.0, 4),
    Row('first_cell_tol', 'acceptance', 'firstCellTolerance', 'float', 0.10, "First-cell thickness tolerance",
        "Rebuilt body layers: an event is rejected when the median first-cell thickness is further than this fraction "
        "from the specified value.", 0.0, 10.0, 4),
    Row('wall_error_tol', 'acceptance', 'wallErrorTolerance', 'float', 0.25, "Layered 2D wall position tolerance",
        "Rebuilt 2D body layers: the wall may lie this share of the stack's total thickness from the body surface.",
        0.0, 10.0, 4),
    Row('max_eos_mismatch', 'acceptance', 'maxEosMismatch', 'float', 1e-10, "Max equation-of-state mismatch",
        "Compressible transfer: largest relative |p - rho R T| after the transfer. 0 switches the check off.",
        0.0, 1.0, 16),
    Row('field_bounds', 'acceptance', 'fieldBounds', 'str', '', "Field bounds",
        "Per-field bounds a transferred field must stay within, as 'field low high' separated by ';' "
        "(for example: T 200 2000; p 0 1e7). Use * for no bound on one side. Empty: no bounds."),
)

ROW_BY_TAG = {r.tag: r for r in ROWS}

RemeshAdvanced = make_dataclass(
    'RemeshAdvanced',
    [(r.attr, object, field(default=r.default)) for r in ROWS],
    namespace={'__doc__': "The Advanced group of the remeshing settings; every default is the pipeline's former constant."})


def parse_field_bounds(text: str) -> dict:
    """``'T 200 2000; p 0 *'`` -> ``{'T': (200.0, 2000.0), 'p': (0.0, None)}``. Raises ValueError on a bad entry."""
    out = {}
    for part in (text or '').split(';'):
        words = part.split()
        if not words:
            continue
        if len(words) != 3:
            raise ValueError(f"field bound '{part.strip()}' must be 'field low high'")
        name, lo, hi = words
        try:
            bounds = tuple(None if w == '*' else float(w) for w in (lo, hi))
        except ValueError:
            raise ValueError(f"field bound '{part.strip()}': low and high must be numbers or *") from None
        if bounds[0] is not None and bounds[1] is not None and bounds[0] > bounds[1]:
            raise ValueError(f"field bound '{part.strip()}': low is above high")
        out[name] = bounds
    return out


def _to_text(value, kind) -> str:
    if kind == 'bool':
        return 'true' if value else 'false'
    if kind == 'int':
        return str(int(value))
    if kind == 'float':
        return repr(float(value))
    if kind == 'str':
        return str(value)
    return value.value


def from_raw(raw, kind, default):
    """A stored value (XML text, or a remeshDict entry as PyFoam reads it) as the row's type; ``default`` when bad."""
    if raw is None:
        return default
    try:
        if kind == 'bool':
            if isinstance(raw, bool):
                return raw
            text = str(raw).strip().lower()
            if text in ('true', 'yes', 'on', '1'):
                return True
            if text in ('false', 'no', 'off', '0', 'none'):
                return False
            return default
        if kind == 'int':
            return int(str(raw).strip())
        if kind == 'float':
            return float(str(raw).strip())
        if kind == 'str':
            text = str(raw).strip()
            return '' if text in ('""', "''") else text.strip('"')
        return kind(str(raw).strip())
    except (TypeError, ValueError):
        return default


def to_element(adv, tag='advanced'):
    return E(tag, *[E(r.tag, _to_text(getattr(adv, r.attr), r.kind)) for r in ROWS])


def from_element(e):
    """Missing element or child (a project saved before the group existed): today's constant."""
    values = {}
    for r in ROWS:
        text = e.findtext(r.tag, default=None, namespaces=nsmap) if e is not None else None
        values[r.attr] = from_raw(text if text is None or text.strip() else None, r.kind, r.default)
    return RemeshAdvanced(**values)


def from_dictionary(section):
    """The ``advanced`` group of ``system/remeshDict`` (missing keys: today's constants)."""
    values = {}
    for r in ROWS:
        raw = section.get(r.tag) if hasattr(section, 'get') else None
        values[r.attr] = from_raw(raw, r.kind, r.default)
    return RemeshAdvanced(**values)


def to_dictionary(adv) -> dict:
    out = {}
    for r in ROWS:
        value = getattr(adv, r.attr)
        if isinstance(value, Enum):
            value = value.value
        elif r.kind == 'float':
            value = float(value)
        elif r.kind == 'int':
            value = int(value)
        elif r.kind == 'str' and not value:
            value = '""'               # an empty entry (`key ;`) is not valid OpenFOAM
        elif r.kind == 'str':
            value = f'"{value}"'
        out[r.tag] = value
    return out


def values(adv) -> dict:
    """``{tag: plain value}`` (enums as their value) for the backend map."""
    out = {}
    for r in ROWS:
        value = getattr(adv, r.attr)
        out[r.tag] = value.value if isinstance(value, Enum) else value
    return out


def validate(adv) -> list:
    errors = []
    for r in ROWS:
        value = getattr(adv, r.attr)
        if r.kind in ('int', 'float') and not (r.lo <= value <= r.hi):
            errors.append(f'Advanced: {r.label} must be between {r.lo:g} and {r.hi:g}.')
    try:
        parse_field_bounds(adv.field_bounds)
    except ValueError as exc:
        errors.append(f'Advanced: {exc}.')
    return errors


def changed(adv) -> list:
    """The rows whose value differs from today's constant."""
    return [r for r in ROWS if getattr(adv, r.attr) != r.default]
