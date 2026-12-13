# Moving-body remeshing: user guide

For anyone who sets up a case where a body moves a long way through the mesh (an oscillating cylinder, a falling sphere,
a flapping wing section) and wants the mesh rebuilt around it when the deformation alone can no longer carry the motion.
Status of every statement is as of the remesher at branch `rm-compress` (2026-11-02); the places where something is
measured name the file that holds the number.

Contents: 1 What it does | 2 Before you start | 3 Turn it on | 4 Set up B01 from the guide | 5 Settings, tab by tab |
6 Presets | 7 What a run looks like and how it stops | 8 Complications and what the remesher does about each |
9 Compressible cases | 10 Limits

## 1. What it does

Each moving body sits in a **protected zone**: the body surface, its prism layers (if the mesh has them) and
`Extra protected rings` more rings of cells. The protected zone moves rigidly with the body. Around it is a **buffer**
of cells that is deformed by the solver's mesh motion (the rigidBodyMotion morph, blended between `innerDistance` and
`outerDistance`). Everything else is retained and does not move.

While the run advances in short chunks, the remesher checks the buffer cells (non-orthogonality, skewness, volume
ratio, and a look-ahead along the predicted motion). When a limit is about to be crossed:

1. a **window** (the buffer, grown if the rules ask for it) is cut out of the mesh;
2. the window is rebuilt with snappyHexMesh (castellate and snap; no layers) at the sizes the old window had;
3. the rebuilt window is stitched to the retained mesh with non-conformal couples (NCC);
4. the fields are moved onto the new cells with a conservative transfer, a short restart test checks the continuity
   error, and the run goes on. A rejected candidate is replaced by the next one (see Recovery).

Only meshes made by **snappyHexMesh or blockMesh** are eligible. Gmsh-made meshes are not supported for remeshing; the
Eligibility display on the General tab says so and lists what is missing.

## 2. Before you start

- The case mesh must come from snappyHexMesh or blockMesh, with the provenance record the application writes next to it.
  The Mesh Source and Eligibility group on the General tab shows *Eligible*, *Eligible (reconstructed)* or *Ineligible*,
  with the failing rules first.
- Remeshing needs a moving body (Dynamic Mesh page, rigid body dynamics). The body must be able to travel its path
  inside the domain: a body that would reach an open boundary stops the run (section 7).
- Set **Reference speed U_ref** (Transfer tab). It normalises the momentum-conservation check and must be non-zero
  when remeshing is on.
- 2D cases (one cell thick, empty front and back) are the best-tested path. 3D works for mesh-only checks; 3D flow runs
  are not yet qualified.

## 3. Turn it on

1. Dynamic Mesh page, Moving-Body Remeshing panel, **General** tab: set **Formulation** to *Local window remesh*.
   (*Whole-mesh rigid motion* moves the entire mesh with the body and never remeshes; *Off* leaves the case alone.)
2. Set **U_ref** on the Transfer tab.
3. Pick a **Preset** (section 6), or leave Balanced.
4. Set **Run** (Run mode group) to *Preview mesh motion* first. It moves the body, remeshes as needed and checks the mesh at every step
   without solving any flow. If the mesh survives the motion here, the full run is worth starting.
5. Optionally press **Preview zones** on the Zones tab (Zones (advanced) group): it builds the zones for the current mesh, writes them into
   `constant/polyMesh` and shows their sizes and the rule results.
6. Run. Stop writes a STOP file; the next Run continues from the last accepted state, also after the project has been
   closed and reopened.

## 4. Set up B01 from the guide

B01 is the in-line oscillating cylinder in fluid at rest (Dutsch, Durst, Becker and Lienhart 1998, J. Fluid Mech. 360,
249-271), Re = 100, KC = 5. It is the benchmark that exists to show a remeshed run follows a deformation-only run.
Its reference values are quoted from secondary papers (`remesh_validation/benchmarks/B01_dutsch1998/README.md`); the
primary was not read.

**Case definition** (non-dimensional, D = 1 m, U_max = 1 m/s; the numbers the validation harness uses,
`remesh_validation/cases/b01/run_b01.py`):

| Item | Value |
|---|---|
| Flow | incompressible, laminar, 2D (one cell thick in z, empty front and back), density 1 |
| Viscosity | nu = U_max D / Re = 0.01 m^2/s |
| Body | circular cylinder, D = 1 m, centred at the origin at t = 0; density 1000 (heavy), one translation joint Px |
| Motion | x(t) = -A sin(2 pi t / T), velocity -U_max at t = 0; T = KC D / U_max = 5 s, A = KC D / (2 pi) = 0.7958 m |
| How the harness imposes it | a linear spring about the origin, stiffness k = m (2 pi / T)^2, initial velocity -1 m/s, with rigidBodyMotion's `test` mode so the fluid force does not feed back. The spring-mass oscillation has exactly the law above. |
| Domain | [-20, 20] x [-20, 20] m, u = 0 on all boundaries, start from rest |
| Mesh "M1" (snappyHexMesh) | background cell 1.0 m; surface refinement level 6 on the cylinder; distance refinement: level 6 within 0.15 m, 5 within 1.8, 4 within 4, 3 within 8, 2 within 12 |
| Time | time step T/1000 = 0.005 s, ddt backward, 2 outer and 2 inner correctors, 6 periods (30 s) |
| Output | force on the cylinder (forces function object); fit the Morison form over periods 3-6 |

**Remesh settings used for B01**

| Setting (tab) | Value |
|---|---|
| Formulation (General) | Local window remesh |
| U_ref (Transfer) | 1 |
| Extra protected rings (Zones, advanced) | 4 |
| Minimum buffer cells (Zones) | 6 |
| Displacement safety factor (Zones) | 2 |
| Predicted displacement (Zones) | 0.7958 m (the amplitude A) |
| Check interval (Remeshing) | 25 steps (a chunk) |
| Max non-orthogonality / Max skewness (Remeshing) | 50 / 2.5 (the harness also passes a volume-ratio threshold of 4.0 through the driver API; the panel's *Min volume ratio* keeps its default) |
| Morph band | inner distance 0.02 D; outer distance = buffer thickness - A - 0.1 D, so the body never drags the window edge |
| Transfer accuracy (Transfer) | First order (the validated one); Second order is available |
| Everything else | defaults |

The morph reference run uses the same mesh with `innerDistance` 0.25 D and `outerDistance` 6 D and no remeshing
(formulation Off). Compare the two force histories: peak and phase of F_x within 1 % / 2 degrees and no jump above 2 %
of the peak at an event are the proposed acceptance criteria.

**What B01 showed so far** (`planning/remesh_p0/PHASE7_VALIDATION.md`): the morph run gives c_d 2.038 and c_i 1.452
(Morison fit over periods 3-6; reference 2.09 / 1.45, secondary). The remeshed run completed all 6 periods with 86
events, all accepted at the first attempt, but its drag is 11.5 % above the morph run, outside the 1 % target. The WP1.3
experiments located the cause in the rebuilt-window mesh quality and size, not in the field transfer (state loss about
0.1 %). So B01 demonstrates that the remeshing runs; the force agreement is **not yet** met.

The harness script builds the mesh and the case itself. The same case set up through the application's own panels has
been verified only for the smaller 2D square-channel case (`tests/test_remesh_guirun_wsl.py`); B01 entered through the
GUI end to end has not been run.

## 5. Settings, tab by tab

Every setting is stored in the project, written into the case (`constant/remeshDict`) and read back; the preset buttons
only fill in values, nothing is stored about the preset itself. Defaults are the shipped ones. "0 = off" and similar
mean what the label says.

### How the panel is laid out

The panel reads from the top down: the **Preset** (quick start), **Essentials at a glance** (mode, run, window,
quality target, with buttons that jump to the tab holding each), then the tabs. Inside the tabs the sections have plain
names: Run mode and limits, Storage, Window zones (advanced), When to remesh (trigger), Window and sizing, Body layers,
Contact detection, Contact (bounce on a wall), Run and recovery, Field transfer, and Quality and acceptance.

* Every control carries a unit, its range, a tooltip with what it does, when to change it and its default with the
  source of that default. Hover over the control.
* A control that is greyed out says why in its tooltip (for example "Turn on 'Bounce on the wall (contact model)' first").
* Next to a threshold with an OpenFOAM limit there is a short hint (for example "checkMesh flags faces above 70 deg"),
  and an orange **Warning** line appears while the value is outside the recommended range (non-orthogonality above 70,
  skewness above 4, a morph strain of 1 or more, a zero reference speed, a target above its fail line).
* Each group has **Reset to recommended**. It is enabled only while the group differs from the defaults; the line under
  the preset counts how many other settings differ. The preset shows *Custom* as soon as one of the four values it owns
  is edited.

### General tab


**Run mode**

| Setting | Default | What it does |
|---|---|---|
| Run | Full run | Full run solves the flow. Preview mesh motion moves the body and remeshes and checks the mesh at every step without solving any flow, to see whether the mesh survives the motion. |
| Archive old time directories | on | Move the time directories of earlier segments of the run into an archive folder so the case folder stays small. Turn off to leave them in place. |
| Time directories kept | 3 | How many of the latest time directories stay in the case folder when old ones are archived. |
| Check the mesh at every step | off | Run checkMesh after every step instead of only at the check interval. Slower but catches a bad mesh at once. Always on for Preview mesh motion. |
| Total cell limit (0 = off) | 0 (off) | Stop the run with a named 'budget' stop when the remeshed mesh would hold more cells than this. The case stays at the last accepted event and can be resumed after raising the limit. 0 = no limit. |

**Storage**

| Setting | Default | What it does |
|---|---|---|
| Old time directories | Rename in place (frees no space) | What happens to old time directories when archiving is on (see Run). Moving them inside the case folder frees no disk space; compressing, moving to another drive or deleting does. A restart always keeps the newest times and every time that holds mesh files the latest time needs. |
| Archive folder | (empty) | The folder old time directories are moved to (it can be on another drive). The case gets its own subfolder there. Used only when the old time directories are moved to another folder. |
| Disk budget for the case (GB) | 0 (no limit) | The most the case folder may hold, in GB. Before every solver chunk and every remesh event the run checks that the next step fits; if not, it archives what it can and otherwise stops with a disk stop that a restart resumes from. 0 means no limit. |
| Free space to keep (GB) | 0 (no limit) | Free space that must stay on the drive of the case, in GB. The run stops cleanly before a step would take the drive below it. 0 means no limit. |
| Event checkpoints kept | 2 | How many event checkpoints (full copies of the restart state taken before an event) stay on disk. Only the newest is used to undo an event; the others are for inspection. |
| Compress older event checkpoints | off | Pack the kept checkpoints other than the newest into compressed files. The newest stays unpacked, so undoing an event is not slower. |

**Formulation**

| Setting | Default | What it does |
|---|---|---|
| Formulation | Off | Off leaves the case exactly as it is. Local window remesh rebuilds a window of cells around each moving body as it travels. Whole-mesh rigid motion moves the entire mesh with the body. |

**Preset**

| Setting | Default | What it does |
|---|---|---|
| Preset | Custom (Balanced values) | Fast, Balanced and Accurate set four settings in one click: the check interval, whether the mesh is checked at every step, the trail release distance and the continuity limit. Nothing else changes, and you can edit any of them afterwards: the panel then shows Custom. The preset is not saved on its own, only the settings are. |

**Mesh source**

| Setting | Default | What it does |
|---|---|---|
| Backend override | None (detected) | Only for meshes whose generator is unknown. The mesh is still eligible only if its geometry and meshing settings can be supplied. Moving-body remeshing supports snappyHexMesh and blockMesh meshes only; Gmsh is retired for remeshing. |

### Zones tab


**Zones (advanced)**

| Setting | Default | What it does |
|---|---|---|
| Extra protected rings | 2 | Extra protected rings k around each body. |
| Minimum buffer cells | 6 | Minimum number of buffer cells between protected and retained cells. |
| Displacement safety factor | 2 | Safety factor on the predicted displacement over one interval. |
| Predicted displacement (m, 0 = rule off) | 0 (rule off) | Distance in metres the body is expected to travel over one remesh interval. 0 turns the buffer-thickness rule off: nothing estimates the distance. |
| Clearance factor | 2 | Clearance to walls and other bodies, in local cell sizes. |
| Minimum body gap factor | 4 | Protected zones of two bodies keep this many cell sizes apart. |
| Max interface normal turn (deg) | 60 | Largest turn of the interface normal accepted when cutting a window (degrees). |
| Layer cell aspect ratio | 3 | A cell counts as a boundary-layer cell above this aspect ratio. |
| Layer growth tolerance | 0.35 | Relative tolerance on the layer growth ratio. |

### Remeshing tab


**Sizing**

| Setting | Default | What it does |
|---|---|---|
| Keep interior refinement | on | Keep the refinement regions of the original mesh inside the rebuilt window instead of meshing the window at one uniform size. |
| Cells across a gap (0 = off) | 3 | Number of cells kept across a narrow gap between a body and a wall or another body. 0 turns gap refinement off. |
| Max layer size jump | 4 | Largest allowed size ratio between neighbouring cells where the rebuilt mesh meets the layers. |
| Background cell size (m, 0 = automatic) | 0 (automatic) | Cell size in metres of the coarse background mesh used to rebuild the window. 0 lets the program choose it from the existing mesh. |
| Interface refinement levels | 0 | Extra refinement levels on the surface where the rebuilt window meets the rest of the mesh. |
| Extra refinement at window interfaces | 1 | Extra refinement levels on the corners and edges of the stepped window interface. 1 keeps the interface coverage; 0 lets the window grow far less but drops 3D coverage to 0.82 and gives a 2D skewness of 10. |
| Refine only interface corners | off | Refine only the stair corners of the interface by the extra levels, not a band along all of it. In 2D this cuts mesh growth from about 2.5x to 1.2-1.5x; in 3D it does not help yet. |
| Release trail beyond (outerDistances, 0 = off) | 3 | Fine cells farther than this many blending distances (the body's outerDistance) from the body are returned to the background cell size when the window is rebuilt, one refinement level per event, so the trail a travelling body leaves does not keep the mesh growing. 0 keeps every fine cell. The distance is never taken inside the band the growing window fills (see the hysteresis). |
| Release hysteresis | 0.25 | Safety band between the cells a growing window takes in and the cells the release coarsens, as a fraction of the growth distance. It stops a cell being refined by the growth and coarsened by the release on alternate events. |

**Trigger**

| Setting | Default | What it does |
|---|---|---|
| Check interval (steps) | 10 | Buffer cells are checked every this many time steps. |
| Max non-orthogonality (deg) | 65 | Remesh when buffer-cell non-orthogonality exceeds this (degrees). |
| Max skewness | 4 | Remesh when buffer-cell skewness exceeds this. |
| Min volume ratio | 0.2 | Remesh when a cell's volume falls below this fraction of its volume at zone construction. |
| Look-ahead (steps) | 5 | Look ahead this many steps along the predicted motion for negative volumes. |
| Quadratic look-ahead | on | Extrapolate the moving points quadratically from the last two chunks, so the look-ahead follows a body that accelerates or turns round. Off: linear. |
| Predict the morph strain and shorten chunks | on | Predict from the body's motion and the morph band width how far the band cells will be compressed, cut the chunk short before the limit, and remesh before a fold rather than after it. On by default: on the 2D ladder it removed the folded chunks. |
| Max predicted morph strain | 0.75 | Largest predicted compression of the band cells when prediction is on. 0.75 matches the volume-ratio limit and gives about today's event count; 0.5 is safer and gives about twice the events. |

### Layers & Contact tab


**Layers**

| Setting | Default | What it does |
|---|---|---|
| Keep wall layers | on | Keep the boundary-layer cells on walls untouched when the window is rebuilt, so the near-wall resolution does not change. |
| Rebuild body layers | off | Release the moving body's rigid zone into the rebuilt window and add its prism layers again on the rebuilt surface, so the near-body mesh is regenerated at every event and the buffer ends on the wall. Off: the layers stay in the rigid zone and move with the body unchanged. The layer count, first thickness and expansion below default to the layers the mesh already has. |
| Body layers | 0 (as the mesh) | Number of body layers to rebuild. 0 = the number the mesh has (measured from the case mesh). |
| First layer thickness | 0 (as the mesh) | Thickness of the first body layer next to the wall, in metres. 0 = the thickness the mesh has. |
| Layer expansion ratio | 0 (as the mesh) | Growth ratio between successive body layers (a value below 1 is taken as 1). 0 = the ratio the mesh has. |

**Contact detection**

| Setting | Default | What it does |
|---|---|---|
| Adaptive narrowing | on | Let the protected zone around a body become thinner automatically when the body gets close to a wall or another body. |
| Minimum protected rings | 0 | Fewest rings of cells that stay protected around the body when the zone is narrowed. |
| Minimum buffer cells (floor) | 3 | Fewest buffer cells that are kept when the zone is narrowed. |
| Contact gap (cell sizes) | 1 | The run stops as contact when the gap between the body and a wall or body is smaller than this many local cell sizes. |

**Contact**

| Setting | Default | What it does |
|---|---|---|
| Bounce on the wall (contact model) | off | Off: the run stops at the named 'contact' stop when the body gets within the contact gap of a wall. On: a soft-sphere spring and damper on the body (a rigid-body restraint evaluated every step) stops the body above the wall and lets it bounce with the restitution below. |
| Dry restitution | 0.5 | Dry restitution coefficient of the body on the wall (rebound speed over impact speed without fluid), a material input. 0.5 is a generic mid-range placeholder, not a measured value: set it for your material. |
| Contact distance (m) | 0 | Physical contact distance in metres (surface roughness or asperity height): solid contact starts at this gap. 0: only the numerical minimum gap applies. The contact starts no closer to the wall than the Contact gap above allows, whatever is set here. |
| Contact time (s, 0 = 20 steps) | 0 (20 steps) | Duration of the contact in seconds; sets the spring stiffness. 0: 20 solver steps. It must span at least 8 steps; the rebound must not change when it is halved (check once). |
| Stiffness (N/m, 0 = from time) | 0 (from the time) | Spring stiffness in N/m. 0: from the contact time and the restitution (recommended). |
| Lubrication | None | Analytic lubrication force on the thin film the mesh cannot resolve. It acts only below the resolved gap and is zero at that gap, so lubrication the mesh resolves is not counted twice. |
| Resolved gap (cell sizes) | 3 | Minimum resolved gap in local cell sizes: the flow is resolved above this gap, the analytic lubrication force acts below it. |
| Wall patch | (nearest planar wall) | Name of the wall patch the body bounces on. Empty: the nearest planar wall patch to each body. |

### Recovery tab


**Recovery**

| Setting | Default | What it does |
|---|---|---|
| Candidates per event | 4 | Candidate meshes tried per remesh event before the run stops. |
| Max window growth (x) | 3 | Largest window size, as a multiple of its default cell count. |
| Max time-step halvings | 3 | Time-step halvings allowed to make an event less deforming. |
| Max extra window rings | 2 | Rings of cells added to the window when the mesher refuses its input geometry (for example a cap that does not close at an earlier seam). |
| Max restart continuity error | 1e-5 | Largest continuity error (the solver's "sum local") the short restart test may print before the new mesh is rejected. Healthy restarts stay below 1e-7. 0 switches the check off. |
| Smooth interior points after snapping | on | When a rebuilt region fails the mesh checks, move its interior points (never the interface points) to reduce non-orthogonality and skewness, and check it again before the attempt is given up. |
| Smoothing skewness target | 3 | 2D remeshing: interior points of the rebuilt cap are moved to cure faces whose skewness is above this value. The mesh check limit is 4. 0 ignores skewness. |
| Last resort: largest window | on | When the candidates of an event are used up, try one more with the largest window allowed (window growth limit, all extra rings, the last mesher strategy) before the run stops. |

### Transfer tab


**Transfer**

| Setting | Default | What it does |
|---|---|---|
| Compressible transfer | Automatic | Whether density and temperature are transferred to the rebuilt mesh. Automatic decides from the solver of the case. |
| Gas constant R (0 = not set) | 0 (read from the case) | Specific gas constant R in J/(kg K) used to rebuild the density. 0 means not set: the value is read from the case. |
| Heat capacity cv (0 = not set) | 0 (read from the case) | Specific heat at constant volume in J/(kg K) used to rebuild the internal energy. 0 means not set: the value is read from the case. |
| Volume mismatch policy | Preserve constants | What the field transfer keeps when the rebuilt window has a slightly different volume than the removed cells (the mesher does not reproduce every stair corner). Preserve constants: a uniform field stays uniform and the integral changes by the volume change. Conserve the integral: the integral is kept to round-off and a uniform field shifts by the volume mismatch. Both numbers are reported for every event. |
| Transfer accuracy | First order | Accuracy of the field transfer onto the rebuilt cells. First order: each new cell takes the volume-weighted mean of the old cells it covers (monotone, smears sharp features). Second order: a limited gradient (Barth and Jespersen) is integrated over the exact intersections of old and new cells; no new extrema appear and the window integral is conserved as before. Costs more time and memory per event; first order is the fallback. |
| Time step after an event | Keep | Time step after an event. Keep: unchanged. Reduce: the step is scaled down so that the Courant number of the rebuilt cells does not exceed the limit (maxCo of the controlDict when it adjusts the step, otherwise the largest Courant number the run had before the event). It is never increased. |
| Carry face fluxes onto the rebuilt window | off | Incompressible cases: write the face velocity Uf (all time levels) and phi on the rebuilt window, divergence free with the fluxes through the interfaces to the retained mesh fixed, so the first pressure correction after an event has nothing to repair. Off: the solver rebuilds Uf from U and projects the flux on the whole mesh. Compressible and VoF cases are refused with a named reason and keep the solver's rebuild. |
| Keep old-time (ddt0) fields | off | Interpolate the CrankNicolson old-time fields (ddt0) onto the rebuilt window. Off: they are dropped, so the first step after an event restarts the time scheme. |
| Sharpen the VoF interface | on | VoF cases: rebuild the alpha interface sharp on the rebuilt window. Off: alpha is only interpolated. |
| Transfer sampling | Refined sampling | Both choices transfer the volume-weighted mean of the old cells each new cell covers; this sets how finely the overlap is sampled (Refined: level 1, Coarse: level 0). If a transfer leaves the field bounds, the event retries with inverse-distance and then cell-point sampling. |
| Reference speed U_ref (m/s) | 0 (must be set) | Reference speed (inlet or characteristic) that normalises the momentum-conservation check. Must be nonzero when remeshing is on. |
| Keep history | off | Keep the checkpoint, candidate meshes and logs of every remesh event; uses more disk space. |


### Acceptance tab

**Acceptance**

A rebuilt mesh is accepted only when every check passes. A mesh between the non-orthogonality target and the fail line is accepted and marked `above_target` in `events.jsonl`; the validation ladder reports it as ACCEPTABLE (PASS at or below the target, FAIL above the fail line).

| Setting | Default | What it does |
|---|---|---|
| Non-orthogonality target (deg) | 65 | A rebuilt mesh at or below this angle is a clean pass. Between the target and the fail line it is still accepted, and the event is marked above target in the event list. Lower it for a stricter study. Source: OpenFOAM 13 meshQualityDict.cfg (snappyHexMesh quality controls): maxNonOrtho 65. |
| Non-orthogonality fail line (deg) | 70 | A rebuilt mesh with a face above this angle is rejected. checkMesh itself is run with this value, so its verdict follows. It cannot go above 90 degrees, where checkMesh reports a hard error. Source: OpenFOAM 13 checkMesh.C: nonOrthThreshold 70 degrees (severely non-orthogonal); above 90 degrees checkMesh reports a hard error. |
| Max skewness | 4 | A rebuilt mesh with a face more skew than this is rejected (a hard fail). checkMesh is run with this value. Source: OpenFOAM 13 checkMesh.C: skewThreshold 4 (highly skew faces). |
| Max aspect ratio | 1000 | A rebuilt mesh with a cell more elongated than this is rejected. Source: OpenFOAM 13 checkGeometry.C: aspectThreshold 1000; our gate since WP0a (REPORT_gates). |
| Interface coverage (%) | 99.5 | The share of each interface between the rebuilt window and the retained mesh that the two sides must cover. Lower it only for a mesher that cannot reproduce every stair corner; the volume tolerance below follows. Source: Coverage tolerance 5e-3 of the snappy and gmsh interfaces (steps.COVERAGE_TOLERANCE, PHASE3_INTERFACES.md). |
| Conservation tolerance (relative) | 0.001 | Largest relative change of mass, momentum or energy of the replaced region that one event may cause. Source: Our gate since WP0a (REPORT_gates): 1e-3 of the conserved quantity per event. |
| Volume tolerance (%) | 0.1 | Largest difference between the volume of the removed cells and of the rebuilt region. The allowance of an event is this plus the coverage deficit the event passed. Source: Measured 7.6e-4 on a snapped circle body (PHASE4_TRANSFER.md); the event's own allowance adds the coverage deficit (0.2 % seen in REPORT_product). |
| Max restart continuity error | 1e-05 | Largest continuity error (the solver's "sum local") the short restart test may print before the new mesh is rejected. 0 switches the check off. Source: REPORT_gates: 600 times the worst healthy restart chunk (1.6e-8), 5 decades under a diverged one. |
| Max cumulative drift (%, 0 = off) | 0.2 | Cumulative volume drift as a fraction of the domain volume: the volume mismatch of every accepted event, times the share of the domain its window held, added up. When the sum goes over this the run stops with the named drift stop on the last accepted event. 0 switches the cap off. Source: Our measurement: the largest sum of the volume mismatch (relative to each window, before the sum was taken as a fraction of the domain volume) over the accepted events of 158 ladder and stress runs is 0.026 %; the default is 8 times that and twice the per-event limit. |
| Pressure final tolerance (0 = default) | 1e-08 | Absolute tolerance of the p / p_rgh solver on the last pressure corrector of a remeshed case. The case writer uses it instead of its loose default so the first step after a remesh restarts with a small continuity error. Source: Our measurement on the product WSL case (test_remesh_product_wsl.py): with the writer's default tolerance the restart continuity error is 7.06e-5 .. 7.31e-5; with this value it is below the 1e-5 limit. |
| Reject an event on any transfer warning | On | On: any warning of the field transfer rejects the event. Off: only a nonconservative fallback rejects it (for a compressible case; an incompressible case records the fallback as a warning). |
| Reject when the solver prints no continuity line | On | On: a restart test that printed no continuity error is rejected, because nothing proves the flow is consistent. Off: that test passes; a printed value above the limit is still rejected. |

## 6. Presets

A preset sets four values in one click and nothing else: the check interval, whether the mesh is checked at every step,
the trail release distance and the continuity limit. It never touches the physics settings (volume policy, transfer,
compressible handling) or the body, zones and sizing, which belong to the case. Edit any value afterwards and the
panel shows *Custom*.

| Preset | Check interval (steps) | Check mesh every step | Release trail beyond | Max restart continuity error | Trade |
|---|---|---|---|---|---|
| Fast | 50 | off | 3 outerDistances | 1e-5 | Each event rebuilds less; a bad mesh is caught later. |
| Balanced | 10 | off | 3 outerDistances | 1e-5 | The shipped defaults. |
| Accurate | 5 | on | 3 outerDistances | 1e-6 | Slower; catches a bad mesh and a poor transfer sooner. |

Where each value comes from is in `foamflow/base/dynamic_mesh/remesh_presets.py`. No benchmark was run per preset as a
group: the values are individually grounded in runs that passed, and the combined timing and accuracy of each preset is
an open item.

## 7. What a run looks like and how it stops

In Results, each event of the timeline is coloured by status, with a legend under the table: **Accepted** (green),
**Accepted, above target** (amber: a quality number is between the target and the fail line, from the `above_target`
flag of `events.jsonl`), **Rejected** (red: no candidate passed, the event was undone) and **Stopped** (blue: the run
ended on a named stop). "What do the stops mean?" lists every named stop in plain words with the first setting to
change. The zone preview names its map classes the same way: Protected zone, Buffer = next window, Morph band, Retained.

**Chunks and events.** The runner advances the solver in chunks (the check interval). After each chunk the trigger looks
at the buffer cells. If it fires, an *event* starts: the case is checkpointed, candidate windows are tried, the fields
are transferred, a short restart test runs, and the event is accepted or the next candidate is tried. Results shows an
event timeline: time, trigger, attempts, quality, conservation numbers and cost of every event.

**Per event, the transfer reports three numbers** (`planning/remesh_p0/CONSERVATION_CONTRACT.md`): the change of the
conserved integrals across the window (remap defect), the volume of the removed and the rebuilt window, and the
integrals themselves so a later run can add them up. The *Volume mismatch policy* (Transfer tab) says which one is kept
exactly when the volumes differ; both numbers are always reported, never silently one.

**When an attempt fails** the recovery ladder runs in this order: another snappy strategy, a larger window (up to
`Max window growth`), extra window rings, halving the time step, and the optional last-resort largest window. A rebuild that fails
the mesh checks (quality) takes the window and strategy steps; any other backend failure tries one strategy and then
halves the time step. Time-step
halving is also used when the free-body coupling diverges (the fluid-body outer iteration alternates in sign and grows
for several steps): the chunk is dropped and rerun at half the time step, and an event right before it is undone.

**Named stops.** A named stop is a controlled end of the run, not a crash. The case is left at the last accepted event,
and the next Run continues from there once the cause is dealt with. There are five:

| Stop | What it means | Setting to change |
|---|---|---|
| `contact` | The gap between a moving body and a wall (or another body) fell below what the remesher can resolve with the cells it keeps there. | *Contact gap (cell sizes)* (Layers & Contact) lower to let bodies come closer; *Cells across a gap* (Remeshing) raise for a finer mesh in the gap; *Minimum buffer cells (floor)* lower so narrowing may thin the buffer further; or turn on the *Bounce on the wall* contact model; a motion that really closes the gap needs a contact treatment of its own. |
| `boundary` | A body came so close to an open boundary patch (inlet, outlet, far field) that the window would have to cross it. A body crossing an open boundary is not supported. | Enlarge the domain or shorten the motion; lower *Contact gap* only if the body stays inside. |
| `budget` | The remeshed mesh would hold more cells than *Total cell limit*. The window grows as the body travels and the trail of fine cells behind it is not released fast enough. | Raise the limit; set *Release trail beyond* (3 is a start) so fine cells far behind the body return to the background size; use a coarser *Background cell size*. |
| `disk` | The next chunk or event would take the case over its *Disk budget* or leave less free space than *Free space to keep* on the run drive. It stops before writing, so no data is lost. | Raise the budget or lower the floor; compress, move or delete old time directories (Storage); keep fewer time directories. |
| `drift` | The cumulative volume drift, as a fraction of the domain volume, of the accepted events added up to more than *Max cumulative drift*. Each event is inside its own tolerance, but the conserved quantities of the replaced regions were shifted the same way too often. | Raise *Max cumulative drift*, or find why every event gains or loses volume (a systematic mesh bias). |

Any other failure ("candidate limit reached", a solver crash) is a plain failure with its own message. The diagnostics
bundle (`diagnostics.write_bundle`) zips what is needed to understand a stop without access to the machine: the
event log, the failing candidate's logs, the settings files, the runner state and the log tails, with a `SUMMARY.txt`
that holds the named-stop explanation or the failure text. Keep *Keep history* on while you investigate a failing case.

**Restart.** Stop, close, reopen and Run again continues from the last accepted event. The newest event checkpoint is
kept uncompressed so an event can be undone quickly.

## 8. Complications and what the remesher does about each

From `planning/remesh_p0/COMPLICATIONS.md`. *Handled* = built and tested; *Partial* = built with a stated gap; *Gap* = not
handled, the case is refused or the run stops with a named reason.

### Boundary layers

| # | Situation | What happens | Status |
|---|---|---|---|
| L1 | Body has prism layers | The layer stack joins the protected zone and moves rigidly; layers are never rebuilt (unless *Rebuild body layers* is on) | Handled in code; mesh-only scenarios with layers are the validation plan |
| L2 | Layer detection at concave corners misses 0.3-0.6 % of layer cells | Two extra protected rings cover them | Partial |
| L3 | A static wall with layers inside a grown window | Wall layer stacks are retained; the window and buffer stop at the top of the stack | Handled |
| L4 | Body approaching a layered wall | Clearance and buffer thickness are measured to the top of the wall layer stack | Handled |
| L5 | Rebuilt cells next to the protected layer top are much larger than the last layer | The interface level follows the outermost layer cell size; reported as `layer_size_jump` (*Max layer size jump*) | Handled |
| L6 | Rotation with layers | Layers rotate with the body, the buffer shears; the rotation re-baseline exists | Partial: a full rotating remesh with layers is a mesh-only scenario |

### Thin clearances and bodies close to boundaries

| # | Situation | What happens | Status |
|---|---|---|---|
| C1 | Body approaching a wall | *Cells across a gap* refine the rebuilt window; *Adaptive narrowing* thins the protected rings (2 to 1 to 0) and the buffer (6 to 3) as the gap closes | Partial: B03 reaches 0.25 dp from the wall |
| C2 | A gap below what any mesh can carry | Named `contact` stop; or the contact model (soft-sphere spring and damper) with *Bounce on the wall* | Handled |
| C3 | Two bodies approaching each other | Gap rule, merged buffers | Partial: mesh-only two-body scenario |
| C4 | Body through a narrow channel | Walls on both sides | Untested beyond the scenario plan |
| C5 | Body approaching an inlet or outlet | Named `boundary` stop | Handled |
| C6 | Body leaving a refined zone into coarse background | Rebuild sizes follow the interface | Partial |

### Shock waves and other resolved interior features

| # | Situation | What happens | Status |
|---|---|---|---|
| S1 | The window holds refinement that is not at its boundary (a shock, a wake box, a free-surface band) | The old window's cell sizes become snappy refinement regions, so the rebuilt window keeps its resolution (*Keep interior refinement*) | Handled |
| S2 | Compressible fields: transferring U and T separately does not conserve momentum and energy where the density jumps | Mass-weighted transfer of U and of the energy or temperature, with p rebuilt from the equation of state. **Qualified in section 9.** | Handled and measured |
| S3 | New extrema across a shock | First-order transfer is monotone; second-order uses a limited gradient. Fields are clipped to bounds | Handled |
| S4 | Positivity of p, rho, T, k, epsilon, omega | p has a lower bound of 0 in compressible cases | Partial |
| S5 | A moving shock leaves the window | Refinement does not follow it: that is adaptive refinement, not body remeshing | Out of scope |

### Motion

| # | Situation | What happens | Status |
|---|---|---|---|
| M1 | Free body coupling diverging when the morph band is thin | Half-time-step rollback; preflight warning `REMESH_MORPH_BAND_THIN` when the band is below about 1.1 m/s x dt | Handled |
| M2 | Large displacement per chunk | Look-ahead volume ratio | Partial |
| M3 | Rotation about an axis not through the last joint, or several rotations | Any chain of P/R/Rs/Euler/composite/floating joints re-bases; a rotation axis not through the rest frame's origin line, and `rotating`/`function` joints, are refused | Handled and verified against OpenFOAM 13 |

### Run cost

| # | Situation | What happens | Status |
|---|---|---|---|
| R1 | Steps slow down as time directories pile up | The runner prunes old time directories (newest with a polyMesh, the last few, anything the user asked to keep) | Handled |
| R2 | Parallel (decomposed) cases | Serial only | Gap |

### Scenarios remeshing cannot do yet

A diaphragm or other flexible wall, a flag, valve leaflets (deforming bodies) need a deforming-body path that does not
exist. A valve closing to zero gap, gears and screw pumps with changing clearances, and water entry with a free surface
inside the window are not qualified. Two vehicles passing are usually better served by a sliding interface.

## 9. Compressible cases

Transferring density and temperature to the rebuilt mesh follows the conservation contract: the **conserved** variables
(rho, rho U, rho E) are moved and conserve their integral over the window; pressure and temperature are then rebuilt
from the case's equation of state, never transferred on their own. Settings: *Compressible transfer* (Automatic reads the
solver of the case), and *Gas constant R* / *Heat capacity cv* when they cannot be read.

**Supported thermo:** perfectGas with hConst or eConst and a pure mixture. Every other equation of state, mixtures of
species and variable-heat-capacity thermo are refused with the model named; so are Compressible and VoF cases when
*Carry face fluxes* is on.

**Qualification on a moving shock** (benchmark B08, `remesh_validation/cases/b08/run_b08.py`,
`tests/test_remesh_compress_wsl.py`): OpenFOAM 13 `fluid` solver on the shockTube tutorial state (p = 1e5 Pa,
T = 348.432 K left of x = 0; p = 1e4 Pa, T = 278.746 K right), a 2D strip with 400 cells of 0.025 m. The shock runs
through six remesh windows 1 m wide; each event replaces the window's 40 cells with 25, 60, 40, 30, 55 or 36 cells, and
the solver restarts on the rebuilt mesh.

| Measurement | Result | Gate |
|---|---|---|
| Mass, x-momentum, total energy of the domain across each event | at most 4.7e-16, 4.7e-16, 1.7e-16 (relative) | 1e-12 |
| Pressure against the equation of state in the rebuilt cells, abs(p - rho R T) / p | 0 | 1e-10 |
| Shock position against the fixed-mesh run, t = 1 to 7 ms | at most 0.0142 m (0.57 of an old cell) | one old cell, 0.025 m |
| Shock position against the exact Riemann solution (Toro 2009) | 0.018 to 0.034 m ahead; the fixed-mesh run is 0.018 to 0.029 m ahead (one cell of smearing in the scheme) | reported |
| Pressure range | exactly the initial range; no new extrema | 1e-4 outside |

The same gate rejects the two ways the transfer can go wrong: transferring p on its own breaks the equation of state
(6e-3 in the rebuilt cells), and interpolating U, T and p component-wise breaks momentum (up to 7e-4 per event),
energy (up to 2.4e-5 per event) and lets the pressure undershoot (9992 Pa against 10000 Pa). Second-order transfer gives
the same conservation (to round-off) and the same shock position.

Two things to know. The solver's own density differs from p/(R T) by 6e-7 in the cells the transfer does not touch
(continuity against the equation of state); that is the solver, not the transfer. And the total energy of the run drifts
by about 1e-5 at each solver restart (7.9e-5 after six restarts, the same with or without a window rebuilt), so
compare the energy of a remeshed run with a run restarted the same number of times.

Not yet qualified: compressible flow around a moving body through the full remesh driver (this qualification replaces
windows on a fixed mesh), species mixtures, other equations of state, and p_rgh.

## 10. Limits

- Eligible meshes: snappyHexMesh and blockMesh only.
- Rigid bodies only; no deforming bodies. Contact is a soft-sphere model, valve closure to zero gap is not supported.
- A body that reaches an open boundary stops the run (`boundary`).
- Decomposed (parallel) cases are not supported yet.
- B01's remeshed drag is 11.5 % above the morph run (section 4); treat remeshed force histories as indicative until that
  gap is closed.
- Second-order transfer costs about 2 to 3 times the time per event (3D window of 54k cells: 112 s against 54 s; B01 event 1: 128 s against 47 s); first order is the default.
