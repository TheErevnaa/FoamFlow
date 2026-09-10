# FoamFlow

**FoamFlow** is an open-source CFD workflow GUI developed by **Erevnaa**.
It originated as a fork of [BARAM](https://github.com/nextfoam/baram) by
NEXTFOAM Inc. and is being restructured into an independent FoamFlow
codebase targeting OpenFOAM Foundation v13.

FoamFlow helps you focus on the physics of your problem with an
intuitive graphical user interface, generating OpenFOAM case directories
and launching solvers via WSL on Windows or natively on Linux/macOS.

## Features
- Pressure-based solver setup (incompressible & compressible)
- Multiphase: VoF, Euler-Euler, Drift Flux, Compressible VoF
- Turbulence: k-ε, k-ω, Spalart-Allmaras, LES, DES
- Species transport
- User-defined scalars

## Supported Platforms
- Ubuntu 22.04 or later (native)
- Windows 10/11 via WSL2
- macOS 12 or later

## Attribution
This software is derived from BARAM, originally developed by NEXTFOAM Inc.
and released under the GNU General Public License v3. The original source
is available at https://github.com/nextfoam/baram.

## Disclaimer
This project is not affiliated with, approved by, or endorsed by:
- OpenCFD Limited (producer of OpenFOAM® under the ESI Group)
- The OpenFOAM Foundation Ltd
- NEXTFOAM Inc.

OpenFOAM® is a registered trademark of OpenCFD Limited.

## License
GPL-3.0 — See [LICENSE](LICENSE) file.
