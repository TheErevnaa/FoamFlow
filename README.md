# FoamFlow

**FoamFlow** is a graphical user interface for **OpenFOAM v13** (OpenFOAM
Foundation release 13), developed by **Erevnaa**. It sets up a CFD case from
mesh to solver settings, writes the OpenFOAM case directory, runs the solver
(through WSL on Windows, natively on Linux) and shows the results.

FoamFlow is only a GUI: every option, bound and default it offers comes from
OpenFOAM 13 itself.

## Features

- Single-region and multi-region cases (fluid, solid, film) on the OpenFOAM 13
  solver modules
- Incompressible and compressible flow, heat transfer and conjugate heat transfer
- Multiphase: VoF, multiphase VoF, drift flux, Euler-Euler
- Turbulence: RANS, LES and DES models
- Species transport and combustion, radiation, Lagrangian particles
- Dynamic mesh and mesh motion, including remeshing
- Boundary conditions, cell zones, fvModels and fvConstraints, monitors
- Results: graphics, plots, reports and video export
- A material library derived from open property data
- Opens ordinary OpenFOAM meshes, and meshes handed over by FoamMesh
- An optional local HTTP API (off by default, this PC only): see
  [docs/LOCAL_API.md](docs/LOCAL_API.md)

## Supported platforms

- Windows 10/11 with WSL2 (OpenFOAM 13 runs in a WSL distribution)
- Linux (Ubuntu 22.04 or later), with OpenFOAM 13 installed natively

## Getting started

See [INSTALL.md](INSTALL.md). In short:

```
pixi install
pixi run gui
```

## Documentation

- [INSTALL.md](INSTALL.md): installing FoamFlow and OpenFOAM 13
- [docs/HOST_ENVIRONMENT.md](docs/HOST_ENVIRONMENT.md): how FoamFlow finds OpenFOAM
- [docs/LOCAL_API.md](docs/LOCAL_API.md): the optional local API
- [docs/remeshing_guide.md](docs/remeshing_guide.md): remeshing

## Credits

FoamFlow derives from BARAM by NEXTfoam Inc. (https://github.com/nextfoam/baram),
released under the GNU General Public License v3; see [NOTICE](NOTICE).

## Disclaimer

This project is not affiliated with, approved by, or endorsed by OpenCFD
Limited, The OpenFOAM Foundation Ltd or NEXTfoam Inc. OpenFOAM® is a
registered trademark of OpenCFD Limited.

## License

FoamFlow is free software, licensed under the GNU General Public License,
version 3 or (at your option) any later version (GPL-3.0-or-later). See
[LICENSE](LICENSE) and [NOTICE](NOTICE).
