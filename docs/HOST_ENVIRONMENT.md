# The OpenFOAM environment another program looks after, the core limit and staged runs

FoamFlow finds OpenFOAM through **Settings > Solver Environment** (API: `app_settings.solver_environment.get`,
`.set`, `.validate`). A program that starts FoamFlow can set the same values for one session, and a WSL machine
can say that another program looks after it. With no variable and no marker everything works as it always did.

## Variables read at start

They hold for this session only, are never stored, and win over the stored settings.

| Variable | Setting | Value |
|---|---|---|
| `FOAMFLOW_EXEC_MODE` | `exec_mode` | `wsl`, `native` or `container` |
| `FOAMFLOW_WSL_DISTRO` | `wsl_distro` | name of the WSL machine; implies `wsl_mode: existing` |
| `FOAMFLOW_WSL_USER` | `wsl_user` | user in that machine |
| `FOAMFLOW_OPENFOAM_BASHRC` | `bashrc` | for example `/opt/openfoam13/etc/bashrc` |
| `FOAMFLOW_OPENFOAM_INSTALL_PATH` | `install_path` | for example `/opt/openfoam13` (else taken from the bashrc) |
| `FOAMFLOW_ENVIRONMENT_MANAGED_BY` | (none) | name of the program that looks after the environment |
| `FOAMFLOW_MAX_CORES` | `max_cores` | most processes a run may use |
| `FOAMFLOW_RUN_LOCATION` | `run_location` | `in_place` or `staged` |
| `FOAMFLOW_STAGING_ROOT` | `staging_root` | folder inside the machine, for example `/home/foamuser/runs` |

A value that cannot be used (a bashrc with shell characters, a staging folder on a Windows drive) is ignored and
listed in `problems` of `get`.

`app_settings.solver_environment.get` says where each value comes from:

* `source`: for the environment as a whole, `stored`, `environment` (variables) or `marker`;
* `sources`: the same for every key; `fixed`: the keys that cannot be changed in this session, with the reason;
* `host`, `managed_by_host`, `note`, `problems`, and `stored` with the stored values behind session values.

`set` refuses a fixed key (code `read_only`) and names who set it. The value in use is accepted, so a whole form
can be sent back. Nothing of the session is written to the settings file.

## An environment a host looks after

With `FOAMFLOW_ENVIRONMENT_MANAGED_BY` (or a marker) FoamFlow offers no set-up, `wsl_mode: managed` is refused, and
a missing part is reported with where to repair it. `tools/openfoam13/install_wsl_runtime.ps1` stops before it
changes anything.

The marker is the file `/etc/erevnaa-runtime.json` in a WSL machine:

```json
{ "owner": "Erevnaa.AI", "version": 1, "name": "ErevnaaRuntime", "user": "foamuser", "bashrc": "/opt/openfoam13/etc/bashrc" }
```

FoamFlow looks for it only in the managed mode and only when its own machine `OpenFOAM13Runtime` is not there. At
start it looks in machines that are running and in `ErevnaaRuntime`; Validate, v13 Readiness and a run look in all
of them. The marked machine is then used as an existing one and is never changed.

## Core limit

`max_cores` (empty: no limit) holds for every MPI run: the run dialog, Run Conditions, decomposition, the result
tools and the API. The number of processes stored in a project is kept; a smaller limit only holds while it is set.
When the stored division (for example 4 x 2 x 2) does not fit the limited number, `scotch` is used for that run.

## Staged runs

With `run_location: staged` the case is copied to `<staging_root>/<case id>` inside the machine and the solver works
there. `system`, `postProcessing` and the log files stay in the case folder, so stopping, residuals and monitors work
as in an ordinary run. Time folders come back when the run ends, is stopped, when the project is opened again after
FoamFlow was closed, or with **Copy Results Back** on the Run page (`run.staged.copy_back`).

Every file is compared after the copy; only then is the staged copy removed. When something fails, the copy is kept,
the message names it, and no new run starts until the results are back or were left there on purpose
(`run.staged.release`). Nothing in the case folder is deleted.

Moving-body remeshing always takes place in the case folder. Container runs cannot be staged: the setting is refused.

## A project folder with a space

OpenFOAM drops spaces and quotes from a case path, so a case under `N:\New folder` could not run. Since 1.1.2 a
space in the project path is a warning only: every OpenFOAM command (meshing, decomposition, the solver serial or
parallel, reconstruction, post-processing) reaches such a folder through a link without the space, made by the
command itself in `/tmp/foamflow-case-links` inside the machine, and gets `-case <link>/...`. The case stays where
it is: time folders, logs and process files are written in the case folder itself; nothing is copied. A staged run
(above) is unchanged. Quotes and shell characters in a path stay refused. Code: `foamflow_core/case_link.py`.
