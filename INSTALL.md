# Installing FoamFlow

FoamFlow runs from source in a [Pixi](https://pixi.sh) environment
(Python 3.14, PySide6, VTK). OpenFOAM 13 is installed separately.

## 1. Get the source

The material library uses Git LFS, so install it before you clone:

```
git lfs install
git clone https://github.com/TheErevnaa/FoamFlow.git
cd FoamFlow
```

## 2. Create the environment

1. Install Pixi: https://pixi.sh (Windows: `winget install prefix-dev.pixi`).
2. In the FoamFlow folder: `pixi install`
3. Build the Qt user-interface and resource modules once, and again after an
   update: `pixi run python convertUi.py`

## 3. Install OpenFOAM 13

- **Linux:** install OpenFOAM 13 from the OpenFOAM Foundation
  (https://openfoam.org/download/), for example to `/opt/openfoam13`.
- **Windows:** install WSL2 with an Ubuntu 22.04 distribution, then run
  `tools/openfoam13/install_wsl_runtime.ps1` in PowerShell. It creates a
  separate WSL distribution (`OpenFOAM13Runtime`) and installs OpenFOAM 13
  in it.

In FoamFlow, **Settings > Solver Environment** says where OpenFOAM 13 is and
checks it. [docs/HOST_ENVIRONMENT.md](docs/HOST_ENVIRONMENT.md) lists the
environment variables that can set the same values for one session.

## 4. Start FoamFlow

```
pixi run gui
```

On Windows, `launch_gui.bat` (with a console) or `foamflow.vbs` (without one)
starts FoamFlow from this folder. They use, in this order: the `FOAMFLOW_PYTHON`
environment variable (the full path of a `python.exe`), the Pixi environment
`.pixi\envs\default\python.exe`, `pixi run gui` when Pixi is on the PATH, and
finally an Anaconda Python in your user folder.

Windows needs nothing extra for Qt: the ICU preload that PyPI Qt needs inside
the Pixi environment is installed with it (`tools/deps/envhooks`).

## pip instead of Pixi

`requirements.txt` is generated from `pixi.lock` for pip users
(`pixi run gen-requirements`). The Pixi environment is the supported one.
