# FoamFlow 1.1.1 — release notes

FoamFlow 1.1.1 follows 1.1.0 (2026-12-13). It is a fix and performance release.
FoamFlow targets OpenFOAM 13 (tag 20260212). FoamFlow and its assistant (MCP)
tools carry the same version number, 1.1.1.

## Large meshes and results

- Meshes of tens of millions of cells open without freezing the window: mesh and
  result reading, section planes, picking, plots and volume numbers run off the
  window thread, with level-of-detail drawing while the view moves.
- OpenFOAM 13 binary meshes and result fields are read directly. New cases write
  binary results by default (the format stays a choice in Run Conditions).
- Results pages can hide the Setup mesh: the Display list has a "Setup mesh"
  group (Mesh, Mesh edges). The assistant operation is `viewport.mesh_context.set`.

## Case setup follows OpenFOAM 13 more closely

- Transient relaxation: with no factors given, `equations { ".*" 1; }` is
  written, as OpenFOAM 13 does.
- `waveTransmissive` gamma is Automatic (Cp/Cv) by default; untick to type it.
- Laminar heat transfer follows OpenFOAM 13 (unityLewisFourier).
- meshToMesh cases use the OpenFOAM 13 layout `constant/meshes/<time>[/<region>]/polyMesh`;
  the mesh location is shown read-only.
- A non-conformal coupling's original patches (nonCouple) get zeroGradient
  turbulence fields, as the OpenFOAM 13 tutorials do.
- An imported chemistry mechanism balances on its inert specie (N2, Ar or air)
  instead of setting the first specie to 1; Generate warns when the initial
  mass fractions do not add up to 1.
- The IATE `kappai` convection scheme follows the case's other scalar schemes.
- Cloud mass reports (cloudMass, cloudMassFlux, cloudBoundaryCollisionForce) are
  offered only for a massive cloud (particleCloud, parcelCloud), as OpenFOAM 13
  requires.

## Parallel runs

- Particle (Lagrangian) cases decompose and run in parallel: before decomposing,
  the cloud libraries move from the case-level `libs` into the function objects
  that need them.
- meshToMesh cases decompose every mesh of the sequence, also with coupled
  patches kept on one processor.
- A failed parallel set-up no longer leaves processor folders behind.
- The WSL checks retry with longer waits before refusing a slow-starting WSL.

## Other fixes

- `0/Phi` and `0/phi` are no longer mixed up on Windows (case-insensitive folders).
- `workflow.status_rows` returns plain rows over the local API.
- Save-time checks, refusals with reasons and many writer corrections found by
  running the OpenFOAM 13 tutorials through FoamFlow.
