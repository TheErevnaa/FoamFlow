# FoamFlow 1.1.2 (test build, not published)

For Erevnaa.AI's hosted window (handover of 2026-12-18): the agent drives the FoamFlow shown in the tab.

- **The Erevnaa.AI key is trusted.** `TRUSTED_CLIENT_KEYS` holds `erevnaa-foamflow-2026-11`. A window started with
  `--api-attach` accepts Erevnaa.AI's signed handshake through the discovery file. Every other key is refused as
  before; `--api-trust-pipe` still trusts its per-launch key only.
- **`--project-folder DIR`.** New projects, Open and Save As start in the host's project; the local API may name
  paths inside it; `/v1/health` and the discovery file report it as `project_folder`.
- **A project folder with a space runs.** OpenFOAM reaches such a folder through a link without the space
  (`/tmp/foamflow-case-links` inside the machine, `-case <link>`), for every OpenFOAM command, serial and
  parallel. The case stays where it is; nothing is copied. A space in a project path is now a warning, not a
  refusal.
- **The host names its window.** The discovery file always carries the writing window's `pid`; with
  `FOAMFLOW_HOST_WINDOW_FILE` set it also says `"hosted": true`.

Without these options and variables FoamFlow behaves as 1.1.1.

## Fixes

- **A FoamMesh project file opens.** A `.foammesh` saved by FoamMesh 1.1.13 or later is a whole project. When it
  holds no FoamFlow hand-off, FoamFlow now imports the volume mesh from the project's `mesh` part (the five
  polyMesh files; patch names and types from its boundary file). It was refused before. A project with a hand-off
  is read as before. The message for a file with neither now points to FoamMesh's Export page > Open in FoamFlow.
- **An imported mesh stays loaded on more than one core.** With a parallel setting above 1, the import prepared the
  parallel workspace at once; a new mesh has no time folder before Initialize, so that failed, the new mesh was
  deleted, and Cell Zone and Boundary Conditions stayed greyed. The preparation no longer fails the import; Run
  prepares the workspace.
- **Numerical Conditions works before a mesh is loaded.** Leaving the page with no region no longer shows
  "numberOfAlphaSpreadIterations could not be written"; its messages no longer block other work.
- **"WSL distro ... is not available" no longer appears by mistake.** A WSL check that fails with no output is
  tried twice more before it counts.
- **A hosted window keeps its process id** (no graphics-preference restart under a host), and a space in a folder
  name no longer hides a shell character in the same name.
