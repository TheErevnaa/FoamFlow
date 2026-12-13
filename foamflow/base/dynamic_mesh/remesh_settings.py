#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Settings model for moving-body local remeshing (planning/MOVING_BODY_REMESHING_PLAN.md).

Everything the user can set for the feature lives here: the formulation, the
zone parameters, the trigger, the recovery limits, the field-transfer options
and the backend override for meshes whose generator is unknown. The model is
stored at ``/dynamicMesh/remesh`` and written to ``system/remeshDict`` for the
driver. Formulation ``off`` is the default and changes nothing about a case.
"""
from __future__ import annotations

from dataclasses import dataclass, fields
from dataclasses import field as dataClassField
from enum import Enum
from typing import Optional

from foamflow.base.dynamic_mesh import remesh_advanced
from foamflow.coredb.libdb import E, nsmap
from foamflow.services.dynamic_mesh.remesh.contracts import RecoveryLimits, ZoneParameters
U_REF_DEFAULT, U_REF_MIN = 1.0, 1e-6   # FF-0795 (owner decision B): U_ref above 0, default 1 m/s

class RemeshFormulation(Enum):
    OFF               = 'off'
    LOCAL_WINDOW      = 'localWindowRemesh'
    WHOLE_MESH_RIGID  = 'wholeMeshRigid'


class MappingMethod(Enum):
    CONSERVATIVE = 'conservative'
    NEAREST      = 'nearest'


class BackendOverride(Enum):
    SNAPPY = 'snappy'
    GMSH   = 'gmsh'     # FF-0804 (owner decision 2026-12-02): kept, Gmsh remeshing is paused, not retired


# FF-0804: a stored or API gmsh backend is refused with this reason (RemeshSettings.validate), never silently
# turned into "None (detected)".
GMSH_PAUSED_REFUSAL = ('Backend override: Gmsh remeshing is paused, so the gmsh backend cannot be used now. '
                       'Accepted with "None (detected)" or snappyHexMesh.')


class CompressibleTransfer(Enum):
    AUTO = 'auto'
    ON   = 'on'
    OFF  = 'off'


class VolumePolicy(Enum):
    """What the transfer preserves when the rebuilt window's volume differs from the removed cells' volume
    (planning/remesh_p0/CONSERVATION_CONTRACT.md): constants (the integral moves by the volume change) or the
    integral (a constant field is shifted by the volume mismatch). Never both."""
    PRESERVE_CONSTANTS = 'preserveConstants'
    CONSERVE_INTEGRAL  = 'conserveIntegral'


class TransferOrder(Enum):
    """Accuracy of the field transfer onto the rebuilt window (transfer_order2.py): the monotone volume-weighted
    mean (first order, today's behaviour) or a limited gradient reconstruction integrated over the exact
    old/new cell intersections (second order, no new extrema, same conservation)."""
    FIRST  = 'first'
    SECOND = 'second'


class DtAfterEvent(Enum):
    """Time step after an event: unchanged (today's behaviour), or reduced so that the Courant number of the
    rebuilt cells does not exceed the target (controlDict maxCo with adjustTimeStep, else the largest Courant
    number the run had before the event) - dt_adapt.py."""
    OFF     = 'off'
    COURANT = 'courant'


class RunMode(Enum):
    FULL         = 'full'
    MESH_PREVIEW = 'meshPreview'


VOLUME_POLICY_LABELS = {
    VolumePolicy.PRESERVE_CONSTANTS: 'Preserve constants (the integral follows the volume)',
    VolumePolicy.CONSERVE_INTEGRAL: 'Conserve the integral (constants shift by the volume mismatch)',
}

TRANSFER_ORDER_LABELS = {
    TransferOrder.FIRST: 'First order (monotone mean of the old cells)',
    TransferOrder.SECOND: 'Second order (limited gradient, exact intersections)',
}

DT_AFTER_EVENT_LABELS = {
    DtAfterEvent.OFF: 'Keep the time step',
    DtAfterEvent.COURANT: 'Reduce it to the Courant limit of the rebuilt cells',
}

class ContactLubrication(str, Enum):
    """Analytic film force below the resolved gap (contact model); a str so 'none' compares equal."""
    NONE     = 'none'
    SPHERE   = 'sphere'
    CYLINDER = 'cylinder'


class ArchiveMode(Enum):
    RENAME   = 'rename'
    COMPRESS = 'compress'
    MOVE     = 'move'
    DELETE   = 'delete'


ARCHIVE_MODE_LABELS = {
    ArchiveMode.RENAME: 'Move into the case archive folder (frees no space)',
    ArchiveMode.COMPRESS: 'Compress into the case archive folder',
    ArchiveMode.MOVE: 'Move to another folder or drive',
    ArchiveMode.DELETE: 'Delete (keeps only what a restart needs)',
}


COMPRESSIBLE_LABELS = {
    CompressibleTransfer.AUTO: 'Automatic (from the case)',
    CompressibleTransfer.ON: 'On',
    CompressibleTransfer.OFF: 'Off',
}

RUN_MODE_LABELS = {
    RunMode.FULL: 'Full run (solve the flow)',
    RunMode.MESH_PREVIEW: 'Preview mesh motion (no flow solved)',
}


FORMULATION_LABELS = {
    RemeshFormulation.OFF: 'Off',
    RemeshFormulation.LOCAL_WINDOW: 'Local window remesh',
    RemeshFormulation.WHOLE_MESH_RIGID: 'Whole-mesh rigid motion',
}

WHOLE_MESH_RIGID_NOTE = (
    'Whole-mesh rigid motion moves the entire mesh with the body, so it is valid '
    'only for far-field cases: the domain boundary must be far enough from the '
    'body that moving it with the body does not change the physics. No remeshing '
    'takes place in this formulation.')


# Names of the XML children, keyed by the ZoneParameters attribute. The element
# names are the attribute names in camelCase so the document reads like the
# dictionary the driver gets.
_ZONE_TAGS = {
    'extra_protected_rings':         ('extraProtectedRings', int),
    'min_buffer_cells':              ('minBufferCells', int),
    'displacement_safety':           ('displacementSafety', float),
    'predicted_displacement':        ('predictedDisplacement', float),
    'clearance_factor':              ('clearanceFactor', float),
    'min_body_gap_factor':           ('minBodyGapFactor', float),
    'max_interface_normal_turn_deg': ('maxInterfaceNormalTurnDeg', float),
    'layer_aspect_min':              ('layerAspectMin', float),
    'layer_growth_tol':              ('layerGrowthTol', float),
}

_RECOVERY_TAGS = {
    'max_candidates_per_event': ('maxCandidatesPerEvent', int),
    'max_window_growth':        ('maxWindowGrowth', float),
    'max_dt_halvings':          ('maxDtHalvings', int),
    'max_extra_rings':          ('maxExtraRings', int),
    'max_continuity_error':     ('maxContinuityError', float),
}


# The settings added for the GUI (Fluent-style remeshing sizing, layers, contact
# detection, compressible transfer, run mode). Each row is
# (attribute, XML/remeshDict group or None for the top level, tag, kind). The
# group and tag are shared by the CoreDB document and ``system/remeshDict``,
# so a name means the same thing everywhere. The remeshDict reader maps these
# keys onto the backend configuration objects (steps.REMESH_DICT_BACKEND_MAP).
_EXTRA = (
    ('keep_interior_refinement', 'sizing',  'keepInteriorRefinement', 'bool'),
    ('gap_cells',                'sizing',  'gapCells',               'int'),
    ('max_layer_size_jump',      'sizing',  'maxLayerSizeJump',       'float'),
    ('background_cell_size',     'sizing',  'backgroundCellSize',     'float'),
    ('interface_levels',         'sizing',  'interfaceLevels',        'int'),
    ('feature_extra_levels',     'sizing',  'featureExtraLevels',     'int'),
    ('interface_corners_only',   'sizing',  'interfaceCornersOnly',   'bool'),
    ('window_release_distance',  'sizing',  'windowReleaseDistance',  'float'),
    ('window_release_hysteresis', 'sizing', 'windowReleaseHysteresis', 'float'),
    ('keep_wall_layers',         'layers',  'keepWallLayers',         'bool'),
    ('rebuild_body_layers',      'layers',  'rebuildBodyLayers',      'bool'),
    ('body_layer_count',         'layers',  'bodyLayerCount',         'int'),
    ('body_layer_first',         'layers',  'bodyLayerFirstThickness', 'float'),
    ('body_layer_expansion',     'layers',  'bodyLayerExpansion',     'float'),
    ('adaptive_narrowing',       'contact', 'adaptiveNarrowing',      'bool'),
    ('min_protected_rings',      'contact', 'minProtectedRings',      'int'),
    ('min_buffer_cells_floor',   'contact', 'minBufferCellsFloor',    'int'),
    ('contact_gap_cells',        'contact', 'contactGapCells',        'float'),
    ('compressible_transfer',    'transfer', 'compressibleTransfer',  CompressibleTransfer),
    ('gas_constant',             'transfer', 'gasConstant',           'float'),
    ('cv',                       'transfer', 'cv',                    'float'),
    ('volume_policy',            'transfer', 'volumePolicy',          VolumePolicy),
    ('transfer_order',           'transfer', 'transferOrder',         TransferOrder),
    ('dt_after_event',           'transfer', 'dtAfterEvent',          DtAfterEvent),
    ('flux_transfer',            'transfer', 'fluxTransfer',          'bool'),
    ('keep_rate_state',          'transfer', 'keepRateState',         'bool'),
    ('sharpen_interface',        'transfer', 'sharpenInterface',      'bool'),
    ('run_mode',                 'run',     'runMode',                RunMode),
    ('archive_old_times',        'run',     'archiveOldTimes',        'bool'),
    ('keep_times',               'run',     'keepTimes',              'int'),
    ('check_mesh_every_step',    'run',     'checkMeshEveryStep',     'bool'),
    ('max_total_cells',          'run',     'maxTotalCells',          'int'),
    ('archive_mode',             'storage', 'archiveMode',            ArchiveMode),
    ('archive_dir',              'storage', 'archiveDir',             'str'),
    ('disk_budget_gb',           'storage', 'diskBudgetGB',           'float'),
    ('disk_free_floor_gb',       'storage', 'diskFreeFloorGB',        'float'),
    ('checkpoints_kept',         'storage', 'checkpointsKept',        'int'),
    ('compress_old_checkpoints', 'storage', 'compressOldCheckpoints', 'bool'),
    ('post_snap_smoothing',      'quality', 'postSnapSmoothing',      'bool'),
    ('smooth_skew',              'quality', 'smoothSkew',             'float'),
    ('last_resort_window',       'quality', 'lastResortWindow',       'bool'),
    ('non_ortho_target',         'acceptance', 'nonOrthoTarget',      'float'),
    ('non_ortho_fail',           'acceptance', 'nonOrthoFail',        'float'),
    ('skew_fail',                'acceptance', 'maxSkewness',         'float'),
    ('max_aspect_ratio',         'acceptance', 'maxAspectRatio',      'float'),
    ('interface_coverage_min',   'acceptance', 'interfaceCoverageMin', 'float'),
    ('conservation_relative',    'acceptance', 'conservationRelative', 'float'),
    ('volume_tolerance',         'acceptance', 'volumeTolerance',     'float'),
    ('max_cumulative_drift',     'acceptance', 'maxCumulativeDrift',  'float'),
    ('reject_on_transfer_warning', 'acceptance', 'rejectOnTransferWarning', 'bool'),
    ('reject_on_missing_continuity', 'acceptance', 'rejectOnMissingContinuity', 'bool'),
    ('morph_predictive',         'morph',   'morphPredictive',           'bool'),
    ('morph_max_strain',         'morph',   'morphMaxStrain',            'float'),
    ('look_ahead_quadratic',     'morph',   'morphQuadraticLookAhead',  'bool'),
    ('contact_model',            'contactModel', 'enabled',           'bool'),
    ('contact_restitution',      'contactModel', 'restitution',       'float'),
    ('contact_distance',         'contactModel', 'contactDistance',   'float'),
    ('contact_time',             'contactModel', 'contactTime',       'float'),
    ('contact_stiffness',        'contactModel', 'stiffness',         'float'),
    ('contact_lubrication',      'contactModel', 'lubrication',       ContactLubrication),
    ('contact_resolved_cells',   'contactModel', 'resolvedGapCells',  'float'),
    ('contact_wall',             'contactModel', 'wall',              'str'),
)
# XML groups, in document order. ``transfer`` keeps the older transfer tags at
# the top level of the element (they predate the group), so only its new tags live in it.
_EXTRA_GROUPS = ('sizing', 'layers', 'contact', 'transfer', 'run', 'storage', 'quality', 'acceptance', 'morph', 'contactModel')


def _extraToText(value, kind) -> str:
    if kind == 'bool':
        return 'true' if value else 'false'
    if kind == 'int':
        return str(int(value))
    if kind == 'float':
        return repr(float(value))
    if kind == 'str':
        return str(value)
    return getattr(value, 'value', value)


def _extraFromText(text, kind, default):
    if text is None or not text.strip():
        return default
    text = text.strip()
    try:
        if kind == 'bool':
            if text not in ('true', 'false'):
                return default
            return text == 'true'
        if kind == 'int':
            return int(text)
        if kind == 'float':
            return float(text)
        if kind == 'str':
            return text
        return kind(text)
    except ValueError:
        return default


def extraElements(settings) -> list:
    """The XML group elements for the settings added in schema v66."""
    out = []
    for group in _EXTRA_GROUPS:
        out.append(E(group, *[E(tag, _extraToText(getattr(settings, attr), kind))
                              for attr, g, tag, kind in _EXTRA if g == group]))
    return out


def extraValuesFromElement(e) -> dict:
    default = RemeshSettings()
    values = {}
    for attr, group, tag, kind in _EXTRA:
        groupElement = e.find(group, namespaces=nsmap)
        text = groupElement.findtext(tag, default=None, namespaces=nsmap) if groupElement is not None else None
        values[attr] = _extraFromText(text, kind, getattr(default, attr))
    return values


def _num(value) -> str:
    return repr(float(value)) if isinstance(value, float) else str(int(value))


def _read(e, tag, cast, default):
    text = e.findtext(tag, default=None, namespaces=nsmap) if e is not None else None
    if text is None or not text.strip():
        return default
    try:
        return cast(text.strip())
    except ValueError:
        return default


@dataclass
class TriggerSettings:
    check_interval_steps: int = 10
    max_non_orthogonality: float = 65.0
    max_skewness: float = 4.0
    min_volume_ratio: float = 0.2
    look_ahead_steps: int = 5

    _TAGS = {
        'check_interval_steps':  ('checkIntervalSteps', int),
        'max_non_orthogonality': ('maxNonOrthogonality', float),
        'max_skewness':          ('maxSkewness', float),
        'min_volume_ratio':      ('minVolumeRatio', float),
        'look_ahead_steps':      ('lookAheadSteps', int),
    }

    @classmethod
    def fromElement(cls, e):
        default = cls()
        return cls(**{name: _read(e, tag, cast, getattr(default, name))
                      for name, (tag, cast) in cls._TAGS.items()})

    def toElement(self, tag='trigger'):
        return E(tag, *[E(t, _num(getattr(self, name))) for name, (t, _) in self._TAGS.items()])

    def validate(self) -> list[str]:
        errors = []
        if self.check_interval_steps < 1:
            errors.append('Trigger: check interval must be at least 1 step.')
        if not 0.0 < self.max_non_orthogonality <= 180.0:
            errors.append('Trigger: maximum non-orthogonality must be in (0, 180] degrees.')
        if self.max_skewness <= 0.0:
            errors.append('Trigger: maximum skewness must be positive.')
        if not 0.0 < self.min_volume_ratio < 1.0:
            errors.append('Trigger: minimum volume ratio must be between 0 and 1 (exclusive).')
        if self.look_ahead_steps < 0:
            errors.append('Trigger: look-ahead steps cannot be negative.')
        return errors


# FA-RB-002: "Keep history" is folded into "Event checkpoints kept" (one control owns pruning). An old project whose
# Keep history was on kept every event: it reads as the most checkpoints the control allows.
KEEP_ALL_CHECKPOINTS = 50


def migrate_keep_history(values: dict, keep_history) -> dict:
    """``values`` (the extra fields read from the file) with ``checkpoints_kept`` raised to ``KEEP_ALL_CHECKPOINTS``
    when the old ``keepHistory`` entry was on (``'true'`` / True / yes / on)."""
    on = keep_history is True or str(keep_history or '').strip().lower() in ('true', 'yes', 'on')
    if on:
        values = dict(values)
        values['checkpoints_kept'] = max(int(values.get('checkpoints_kept', 2)), KEEP_ALL_CHECKPOINTS)
    return values


@dataclass
class RemeshSettings:
    formulation: RemeshFormulation = RemeshFormulation.OFF
    zones: ZoneParameters = dataClassField(default_factory=ZoneParameters)
    trigger: TriggerSettings = dataClassField(default_factory=TriggerSettings)
    recovery: RecoveryLimits = dataClassField(default_factory=RecoveryLimits)
    mapping_method: MappingMethod = MappingMethod.CONSERVATIVE
    # Reference speed that normalises the momentum-conservation check
    # (rho_ref * U_ref * V_window).  FF-0795 (owner decision B, 2026-11-30):
    # always above 0 (the panel minimum is U_REF_MIN), default 1 m/s.
    u_ref: float = U_REF_DEFAULT
    backend_override: Optional[BackendOverride] = None

    # ---- Remeshing (sizing)
    keep_interior_refinement: bool = True      # keep refinement regions inside the rebuilt window
    gap_cells: int = 3                         # cells kept across a narrow gap; 0 = off
    max_layer_size_jump: float = 4.0           # largest cell-size ratio between neighbouring layers
    background_cell_size: float = 0.0          # 0 = automatic
    interface_levels: int = 0                  # extra refinement levels on the window interface
    # extra levels on the corners and edges of the stepped window interface; 1 keeps interface coverage, 0 drops 3D
    # coverage to 0.82 and gives 2D skewness 10 (REPORT_windows2.md)
    feature_extra_levels: int = 1
    interface_corners_only: bool = False       # WP2.3: refine only the stair corners, not a band along the whole interface
    # bounded windows (WP2.3): fine cells farther than this many outerDistances from the body return to the
    # background size, one level per event; 0 = off. The hysteresis keeps the release outside the band a growing
    # window fills (grow target x (1 + hysteresis)).
    # 3 by default (the Fast preset's own value): t2-box.L.oscillate 2.48x -> 1.41x and t2-box.plain.translate 3.32x
    # -> 1.30x together with the slab-base and recovery-strategy changes of the 3dshrink package
    window_release_distance: float = 3.0
    window_release_hysteresis: float = 0.25
    # ---- Layers
    keep_wall_layers: bool = True
    # WP2.1/2.2: release the body's protected zone into the rebuilt window and add the body's prism layers on the
    # rebuilt surface (remesh/ownership.py, planning/remesh_p0/ZONE_OWNERSHIP.md). Off = the layers stay in the
    # rigid protected zone. Count, first-layer thickness and expansion ratio default to the layers the mesh has
    # (0 = measure); a value above 0 overrides the measured one.
    rebuild_body_layers: bool = False
    body_layer_count: int = 0
    body_layer_first: float = 0.0
    body_layer_expansion: float = 0.0
    # ---- Contact detection
    adaptive_narrowing: bool = True
    min_protected_rings: int = 0
    min_buffer_cells_floor: int = 3
    contact_gap_cells: float = 1.0             # stop threshold in local cell sizes
    # ---- Transfer (compressible)
    compressible_transfer: CompressibleTransfer = CompressibleTransfer.AUTO
    gas_constant: float = 0.0                  # 0 = not set
    cv: float = 0.0                            # 0 = not set
    volume_policy: VolumePolicy = VolumePolicy.PRESERVE_CONSTANTS
    transfer_order: TransferOrder = TransferOrder.FIRST
    dt_after_event: DtAfterEvent = DtAfterEvent.OFF
    # WP2.10: plan each chunk from the morph strain predicted from the joint state and the band width, fire before
    # the fold; quadratic look-ahead of the points instead of linear. On by default: 2D quick ladder 2 PASS vs 1 PASS +
    # 1 ACCEPTABLE, wall rungs no longer fold to non-orthogonality 180 (REPORT_defaults.md)
    morph_predictive: bool = True
    morph_max_strain: float = 0.75   # smallest band cell kept at 1/4 volume; 2D ladder: about base event count, no folded chunk (REPORT_morph.md)
    look_ahead_quadratic: bool = True
    flux_transfer: bool = False                # WP1.5: carry Uf / phi onto the rebuilt window (incompressible)
    keep_rate_state: bool = False              # interpolate CrankNicolson ddt0 fields instead of dropping them
    sharpen_interface: bool = True             # VoF: rebuild the alpha interface sharp on the rebuilt window
    # ---- Run
    run_mode: RunMode = RunMode.FULL
    archive_old_times: bool = True
    keep_times: int = 3
    check_mesh_every_step: bool = False        # forced on in meshPreview (see ``checksEveryStep``)
    max_total_cells: int = 0                   # stop with the named `budget` stop above this many cells; 0 = off
    # ---- Storage (what archiving does, the disk budget, checkpoint retention); the defaults limit nothing
    archive_mode: ArchiveMode = ArchiveMode.RENAME
    archive_dir: str = ''                      # folder for ``move``
    disk_budget_gb: float = 0.0                # GB the case folder may hold; 0 = off
    disk_free_floor_gb: float = 0.0            # GB that must stay free on the run drive; 0 = off
    checkpoints_kept: int = 2
    compress_old_checkpoints: bool = False
    # ---- Mesh quality (WP2.4 / WP2.8)
    post_snap_smoothing: bool = True           # smooth the interior points of a region checkMesh rejected, then re-check
    smooth_skew: float = 3.0                   # 2D cap: cure faces above this skewness (0 = skewness not looked at)
    last_resort_window: bool = True            # last candidate of an event: the largest window allowed
    # ---- Acceptance (recovery.py ValidationThresholds; acceptance.py holds the sources of the defaults).
    # Non-orthogonality: the target is snappyHexMesh's meshQualityControls maxNonOrtho default (65 degrees); the fail
    # line is the angle above which OpenFOAM's checkMesh counts a face as severely non-orthogonal (70 degrees).
    non_ortho_target: float = 65.0
    non_ortho_fail: float = 70.0
    skew_fail: float = 4.0                     # checkMesh "highly skew faces" limit (maxSkewness 4)
    max_aspect_ratio: float = 1000.0           # recovery.py ValidationThresholds since WP0a (checkMesh's own limit is 1000)
    interface_coverage_min: float = 99.5       # percent; 100 x (1 - 5e-3), the snappy / gmsh coverage tolerance (steps.COVERAGE_TOLERANCE)
    conservation_relative: float = 1e-3        # largest relative change of a conserved quantity in one event
    volume_tolerance: float = 0.1              # percent; base volume mismatch of a snapped region (steps.volume_rtol 1e-3), plus the coverage deficit
    max_cumulative_drift: float = 0.2          # percent; sum over the accepted events of the volume mismatch; 0 = off
    reject_on_transfer_warning: bool = True    # False: only nonconservative fallbacks reject an event
    reject_on_missing_continuity: bool = True  # False: a solver that prints no continuity line does not reject
    # ---- Contact model (WP3.3). Off: the body stops at the named ``contact`` stop above the wall (today's behaviour).
    # The three scales stay separate: contact_distance (physical, roughness), contact_resolved_cells (lubrication acts
    # below this many local cells), contact_gap_cells (numerical minimum gap, above, in the Contact detection group).
    contact_model: bool = False
    contact_restitution: float = 0.5           # dry restitution coefficient of the soft sphere, (0, 1]
    contact_distance: float = 0.0              # m, gap where solid contact starts; 0: the numerical scale only
    contact_time: float = 0.0                  # s, duration of the contact; 0: 20 solver steps
    contact_stiffness: float = 0.0             # N/m, 0: from the contact time and the restitution
    contact_lubrication: ContactLubrication = ContactLubrication.NONE          # none | sphere | cylinder: analytic film force below the resolved gap
    contact_resolved_cells: float = 3.0        # lubrication acts below this many local cells (the mesh resolves above)
    contact_wall: str = ''                     # wall patch; empty: the nearest wall patch to the body
    # ---- Advanced (FA-A76-3, -8 .. -13, FA-A77-8, -9): the pipeline's former constants, defaults unchanged
    advanced: object = dataClassField(default_factory=remesh_advanced.RemeshAdvanced)

    @property
    def checks_every_step(self) -> bool:
        return self.check_mesh_every_step or self.run_mode == RunMode.MESH_PREVIEW

    @property
    def enabled(self) -> bool:
        return self.formulation != RemeshFormulation.OFF

    @classmethod
    def fromElement(cls, e):
        if e is None:
            return cls()

        try:
            formulation = RemeshFormulation(e.findtext('formulation', default='off', namespaces=nsmap))
        except ValueError:
            formulation = RemeshFormulation.OFF
        try:
            mapping = MappingMethod(e.findtext('mappingMethod', default='conservative', namespaces=nsmap))
        except ValueError:
            mapping = MappingMethod.CONSERVATIVE
        overrideText = (e.findtext('backendOverride', default='', namespaces=nsmap) or '').strip()
        try:
            override = BackendOverride(overrideText) if overrideText else None
        except ValueError:
            override = None

        zoneElement = e.find('zones', namespaces=nsmap)
        zoneDefault = ZoneParameters()
        zones = ZoneParameters(**{name: _read(zoneElement, tag, cast, getattr(zoneDefault, name))
                                  for name, (tag, cast) in _ZONE_TAGS.items()})
        recoveryElement = e.find('recovery', namespaces=nsmap)
        recoveryDefault = RecoveryLimits()
        recovery = RecoveryLimits(**{name: _read(recoveryElement, tag, cast, getattr(recoveryDefault, name))
                                     for name, (tag, cast) in _RECOVERY_TAGS.items()})

        return cls(formulation=formulation,
                   zones=zones,
                   trigger=TriggerSettings.fromElement(e.find('trigger', namespaces=nsmap)),
                   recovery=recovery,
                   mapping_method=mapping,
                   u_ref=_read(e, 'uRef', float, U_REF_DEFAULT),
                   backend_override=override,
                   advanced=remesh_advanced.from_element(e.find('advanced', namespaces=nsmap)),
                   **migrate_keep_history(extraValuesFromElement(e),
                                          e.findtext('keepHistory', default='false', namespaces=nsmap)))

    def toElement(self, tag='remesh'):
        return E(tag,
                 E('formulation', self.formulation.value),
                 E('zones', *[E(t, _num(getattr(self.zones, name))) for name, (t, _) in _ZONE_TAGS.items()]),
                 self.trigger.toElement('trigger'),
                 E('recovery', *[E(t, _num(getattr(self.recovery, name)))
                                 for name, (t, _) in _RECOVERY_TAGS.items()]),
                 E('mappingMethod', self.mapping_method.value),
                 E('uRef', _num(float(self.u_ref))),
                 E('backendOverride', self.backend_override.value if self.backend_override else ''),
                 *extraElements(self),
                 remesh_advanced.to_element(self.advanced))

    def validate(self) -> list[str]:
        """Human-readable problems with the values; empty when the settings are usable.

        Range checks apply whatever the formulation, so a stored value is never
        nonsense. U_ref is only demanded for the local-window formulation.
        """
        z = self.zones
        errors = []
        if z.extra_protected_rings < 0:
            errors.append('Zones: extra protected rings cannot be negative.')
        if z.min_buffer_cells < 1:
            errors.append('Zones: minimum buffer cells must be at least 1.')
        if z.displacement_safety < 1.0:
            errors.append('Zones: displacement safety factor must be at least 1.')
        if z.predicted_displacement < 0.0:
            errors.append('Zones: predicted displacement cannot be negative.')
        if z.clearance_factor <= 0.0:
            errors.append('Zones: clearance factor must be positive.')
        if z.min_body_gap_factor <= 0.0:
            errors.append('Zones: minimum body gap factor must be positive.')
        if not 0.0 < z.max_interface_normal_turn_deg <= 180.0:
            errors.append('Zones: maximum interface normal turn must be in (0, 180] degrees.')
        if z.layer_aspect_min <= 1.0:
            errors.append('Zones: layer aspect ratio threshold must be greater than 1.')
        if not 0.0 < z.layer_growth_tol < 1.0:
            errors.append('Zones: layer growth tolerance must be between 0 and 1 (exclusive).')
        errors.extend(self.trigger.validate())
        r = self.recovery
        if r.max_candidates_per_event < 1:
            errors.append('Recovery: at least 1 candidate per event is required.')
        if r.max_window_growth < 1.0:
            errors.append('Recovery: window growth limit must be at least 1.')
        if r.max_dt_halvings < 0:
            errors.append('Recovery: time-step halvings cannot be negative.')
        if r.max_continuity_error < 0.0:
            errors.append('Recovery: the restart-test continuity error limit cannot be negative.')
        if self.u_ref < 0.0:
            errors.append('Transfer: reference speed U_ref cannot be negative.')
        if self.smooth_skew < 0.0:
            errors.append('Quality: the smoothing skewness target cannot be negative.')
        errors.extend(self._validateAcceptance())
        errors.extend(self._validateContactModel())
        errors.extend(self._validateExtra())
        errors.extend(remesh_advanced.validate(self.advanced))
        if self.formulation == RemeshFormulation.LOCAL_WINDOW and self.u_ref <= 0.0:
            errors.append('Transfer: set a nonzero reference speed U_ref (inlet or characteristic speed).')
        if self.backend_override == BackendOverride.GMSH:
            errors.append(GMSH_PAUSED_REFUSAL)
        return errors

    def _validateAcceptance(self) -> list[str]:
        errors = []
        if not (self.non_ortho_target > 0.0 and 0.0 < self.non_ortho_fail <= 90.0):   # a target above the fail line just leaves no ACCEPTABLE band
            errors.append('Acceptance: the non-orthogonality target must be positive and the fail line at most 90 degrees '
                          '(checkMesh rejects above 90 whatever is set).')
        if self.skew_fail <= 0.0:
            errors.append('Acceptance: the skewness limit must be positive.')
        if self.max_aspect_ratio <= 1.0:
            errors.append('Acceptance: the aspect ratio limit must be greater than 1.')
        if not 0.0 < self.interface_coverage_min <= 100.0:
            errors.append('Acceptance: the interface coverage must be in (0, 100] percent.')
        if self.conservation_relative <= 0.0:
            errors.append('Acceptance: the conservation tolerance must be positive.')
        if self.volume_tolerance < 0.0:
            errors.append('Acceptance: the volume tolerance cannot be negative.')
        if self.max_cumulative_drift < 0.0:
            errors.append('Acceptance: the cumulative drift limit cannot be negative (0 = off).')
        return errors

    def _validateContactModel(self) -> list[str]:
        errors = []
        if not (0.0 < self.contact_restitution <= 1.0):
            errors.append('Contact model: the dry restitution coefficient must be in (0, 1].')
        if self.contact_distance < 0.0:
            errors.append('Contact model: the contact distance cannot be negative.')
        if self.contact_time < 0.0 or self.contact_stiffness < 0.0:
            errors.append('Contact model: the contact time and the stiffness cannot be negative.')
        if self.contact_lubrication not in tuple(ContactLubrication):
            errors.append('Contact model: lubrication must be none, sphere or cylinder.')
        if self.contact_resolved_cells < 0.0:
            errors.append('Contact model: the resolved-gap threshold cannot be negative.')
        return errors

    def _validateExtra(self) -> list[str]:
        errors = []
        if self.gap_cells < 0:
            errors.append('Remeshing: cells across a narrow gap cannot be negative.')
        if self.morph_max_strain <= 0.0:
            errors.append('Trigger: the largest predicted morph strain must be positive.')
        if self.max_layer_size_jump < 1.0:
            errors.append('Remeshing: maximum layer size jump must be at least 1.')
        if self.background_cell_size < 0.0:
            errors.append('Remeshing: background cell size cannot be negative.')
        if self.interface_levels < 0:
            errors.append('Remeshing: interface refinement levels cannot be negative.')
        if self.feature_extra_levels < 0:
            errors.append('Remeshing: extra refinement at window interfaces cannot be negative.')
        if self.window_release_distance < 0.0:
            errors.append('Remeshing: window release distance cannot be negative.')
        if self.window_release_hysteresis < 0.0:
            errors.append('Remeshing: window release hysteresis cannot be negative.')
        if self.body_layer_count < 0:
            errors.append('Layers: the body layer count cannot be negative.')
        if self.body_layer_first < 0.0:
            errors.append('Layers: the body first-layer thickness cannot be negative.')
        if self.body_layer_expansion < 0.0:
            errors.append('Layers: the body layer expansion ratio cannot be negative (0 = measure).')
        if self.max_total_cells < 0:
            errors.append('Run: the total-cell limit cannot be negative.')
        if self.min_protected_rings < 0:
            errors.append('Contact: minimum protected rings cannot be negative.')
        if self.min_buffer_cells_floor < 1:
            errors.append('Contact: minimum buffer cells floor must be at least 1.')
        if self.contact_gap_cells < 0.0:
            errors.append('Contact: contact gap threshold cannot be negative.')
        if self.gas_constant < 0.0:
            errors.append('Transfer: gas constant cannot be negative.')
        if self.cv < 0.0:
            errors.append('Transfer: cv cannot be negative.')
        if self.keep_times < 1:
            errors.append('Run: at least 1 time directory must be kept.')
        if self.disk_budget_gb < 0.0:
            errors.append('Storage: the disk budget cannot be negative.')
        if self.disk_free_floor_gb < 0.0:
            errors.append('Storage: the free-space floor cannot be negative.')
        if self.checkpoints_kept < 1:
            errors.append('Storage: at least 1 checkpoint must be kept.')
        if self.archive_mode == ArchiveMode.MOVE and self.archive_old_times and not self.archive_dir.strip():
            errors.append('Storage: choose the folder old time directories are moved to.')
        return errors

    def toDictionary(self, minBufferThickness: Optional[float] = None) -> dict:
        """The content of ``system/remeshDict`` (empty when the formulation is off)."""
        if not self.enabled:
            return {}
        z, t, r = self.zones, self.trigger, self.recovery
        data = {
            'formulation': self.formulation.value,
            'zones': {_ZONE_TAGS[f.name][0]: getattr(z, f.name) for f in fields(z)
                      if f.name in _ZONE_TAGS},
            'trigger': {tag: getattr(t, name) for name, (tag, _) in TriggerSettings._TAGS.items()},
            'recovery': {_RECOVERY_TAGS[f.name][0]: getattr(r, f.name) for f in fields(r)
                         if f.name in _RECOVERY_TAGS},
            'transfer': {
                'mappingMethod': self.mapping_method.value,
                'Uref': float(self.u_ref),
            },
            'backendOverride': self.backend_override.value if self.backend_override else 'none',
        }
        self._addExtraToDictionary(data)
        data['advanced'] = remesh_advanced.to_dictionary(self.advanced)
        if self.formulation == RemeshFormulation.LOCAL_WINDOW:
            # rigidBodyMotion's outerDistance is capped at the thinnest buffer
            # once the zones exist; until then the driver has to apply the cap.
            # FA-ORCH-1: outerDistanceCap is a record only; case_zones applies the cap itself.
            if minBufferThickness is None:
                data['outerDistanceCap'] = 'pending'
            else:
                data['outerDistanceCap'] = float(minBufferThickness)
        return data

    def _addExtraToDictionary(self, data: dict):
        for attr, group, tag, kind in _EXTRA:
            value = getattr(self, attr)
            if isinstance(value, Enum):
                value = value.value
            elif kind == 'float':
                value = float(value)
            elif kind == 'int':
                value = int(value)
            elif kind == 'str' and not value:
                value = '""'              # an empty entry (`key ;`) is not valid OpenFOAM
            data.setdefault(group, {})[tag] = value
        # meshPreview checks every step whatever the box says
        data['run']['checkMeshEveryStep'] = self.checks_every_step


# ==== FF-0795 (owner decision B, 2026-11-30): a stored U_ref of 0 =========================
def settle_u_ref(values: dict, base) -> dict:
    """The values to store over ``base``, with the old "not set" U_ref of 0 settled.

    The template and older projects store uRef 0.  The window cannot show 0 (its minimum is
    U_REF_MIN) and shows the default 1 m/s instead, and the API may leave u_ref out.  One
    rule for both paths (``commands/remesh/rules.apply_values``):
    * the local window uses U_ref: it takes the value given, or the default when none is;
    * any other formulation does not use U_ref: a given value equal to the shown default
      leaves the stored 0 as it is, so saving an untouched page changes nothing.
    """
    if base is None or base.u_ref != 0.0:
        return values
    try:
        local = RemeshFormulation(values.get('formulation', base.formulation)) is RemeshFormulation.LOCAL_WINDOW
    except ValueError:
        return values                     # an unknown formulation is refused by from_dict
    given = values.get('u_ref')
    if local and given is None:
        return {**values, 'u_ref': U_REF_DEFAULT}
    if not local and given == U_REF_DEFAULT:
        return {**values, 'u_ref': 0.0}
    return values
