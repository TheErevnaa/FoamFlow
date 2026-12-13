# -*- coding: utf-8 -*-
"""What the Help dialogs show, without widgets (the dialogs build their views from these).

* ``SOFTWARES``: Help > About > Third-party Softwares (name, version, url, licence, licence url).
* ``attribution_files``: Help > About > Material Library Data (the library's ATTRIBUTION.md and
  every file of its licences/ folder, in display order).
* ``capability_rows``: Help > OpenFOAM v13 Capability Matrix (one row per physics family).
"""
from __future__ import annotations

from pathlib import Path

SOFTWARES = [
    ('PySide6', '6.11.1', 'https://pypi.org/project/PySide6/', 'Commercial, GPLv2, LGPLv3', 'https://pypi.org/project/PySide6/'),
    ('VTK', '9.6.2', 'https://vtk.org/', 'BSD-3-Clause license', 'https://vtk.org/about/#license'),
    ('Matplotlib', '3.10.9', 'https://matplotlib.org/stable/index.html', 'BSD compatible', 'https://matplotlib.org/stable/users/project/license.html'),
    ('NumPy', '2.4.6', 'https://numpy.org/', 'BSD-3-Clause license', 'https://numpy.org/doc/stable/license.html'),
    ('SciPy', '1.17.1', 'https://scipy.org/', 'BSD-3-Clause license', 'https://github.com/scipy/scipy/blob/main/LICENSE.txt'),
    ('lxml', '6.0.4', 'https://lxml.de/', 'BSD-3-Clause license', 'https://github.com/lxml/lxml/blob/master/LICENSE.txt'),
    ('xmlschema', '4.3.2', 'https://github.com/sissaschool/xmlschema', 'MIT license', 'https://github.com/sissaschool/xmlschema/blob/master/LICENSE'),
    ('qasync', '0.27.1', 'https://github.com/CabbageDevelopment/qasync', 'BSD-2-Clause license', 'https://github.com/CabbageDevelopment/qasync/blob/master/LICENSE'),
    ('ionicons', '', 'https://ionic.io/ionicons', 'Completely open source, MIT licensed', 'https://ionic.io/ionicons'),
    ('PyFoam', '', 'https://pypi.org/project/PyFoam', 'GPLv2+', 'https://pypi.org/project/PyFoam/'),
]


def library_dir() -> Path:
    from resources import resource
    return resource.file('material_library')


def attribution_files(root: Path = None):
    """[(tab title, path, is_markdown)] for ATTRIBUTION.md and each licences/* file, in display order."""
    root = library_dir() if root is None else Path(root)
    out = []
    att = root / 'ATTRIBUTION.md'
    if att.is_file():
        out.append(('Attribution', att, True))
    lic = root / 'licences'
    if lic.is_dir():
        for p in sorted(lic.iterdir(), key=lambda q: q.name.lower()):
            if p.is_file():
                out.append((p.stem.replace('_', ' '), p, False))
    return out


# --------------------------------------------------------------------------- capability matrix

COLUMNS = ['Physics', 'Status', 'GUI Support', 'Dict Writer', 'Validation', 'Test Case']

FAMILY_NAMES = {
    "incompressible_single_phase": "Incompressible Single-Phase",
    "compressible_isothermal_single_phase": "Compressible Isothermal",
    "single_phase_with_energy": "Buoyant Thermal / Energy",
    "compressible_single_phase": "Compressible Thermal",
    "conjugate_heat_transfer": "CHT (Multi-Region)",
    "vof_two_phase": "VoF (Two-Phase)",
    "vof_cavitation": "VoF Cavitation",
    "vof_multiphase": "VoF Multiphase (>2 phases)",
    "euler_euler": "Euler-Euler Multiphase",
    "drift_flux": "Drift Flux (Mixture)",
    "compressible_vof": "Compressible VoF",
    "compressible_multiphase_vof": "Compressible Multiphase VoF",
    "dpm_inert": "DPM (Inert Particles)",
    "dpm_droplet": "DPM (Droplets)",
    "dpm_combusting": "DPM (Combusting)",
    "density_based_compressible": "Density-Based Compressible",
    "premixed_combustion": "Premixed Combustion (XiFluid)",
    "isothermal_film_standalone": "Isothermal Film (Standalone)",
    "isothermal_film_coupled": "Isothermal Film (Coupled)",
    "dpm_dense_colliding": "Dense DPM (Colliding/DEM)",
    "dpm_dense_mppic": "Dense DPM (MPPIC)",
    "solid_displacement": "Solid Displacement (Structural)",
}


def capability_families() -> list:
    from foamflow.openfoam.capability_registry import CapabilityRegistry
    return list(CapabilityRegistry.instance()._families.values())


def status_text(status) -> str:
    from foamflow.openfoam.capability_registry import ImplementationLevel, ImplementationWave
    if isinstance(status, ImplementationLevel):
        if status == ImplementationLevel.L6_PARITY_COMPLETE:
            return "Stable"
        elif status == ImplementationLevel.L5_PARITY_CANDIDATE:
            return "Stable Candidate"
        elif status in (ImplementationLevel.L3_GUI_REACHABLE_PARTIAL, ImplementationLevel.L4_HIDDEN_PARTIAL):
            return "Beta"
        elif status == ImplementationLevel.L2_RESOLVER_CATALOG_PARTIAL:
            return "Experimental"
        else:
            return "Planned"
    elif isinstance(status, ImplementationWave):
        return "Planned"
    return "Planned"


def capability_row(family) -> list:
    """The table's cells for one physics family (see COLUMNS)."""
    return [
        FAMILY_NAMES.get(family.key, family.key),
        status_text(family.status),
        '✅' if family.gui_reachable else '❌',
        '✅' if family.adapter else '❌',
        '✅' if family.runtime_tested else ('⚠️' if family.adapter else '❌'),
        '✅' if family.golden_tested else '❌',
    ]


def capability_detail(family) -> dict:
    """What the detail box shows for the selected family."""
    return {'key': family.key,
            'status_detail': family.status.value if hasattr(family.status, 'value') else str(family.status),
            'executable': family.executable, 'solver_module': family.solver_module or '',
            'support_reason': family.support_reason if family.support_reason else "No description",
            'known_gaps': list(family.known_gaps or []),
            'blocking_work': family.blocking_work if family.blocking_work else "None"}
