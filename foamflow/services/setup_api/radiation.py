# -*- coding: utf-8 -*-
"""View-factor participating patch types (API_CONTRACTS §12.1, field
``radiation.viewFactor.patchTypes``, op SET-06; owner SETUP).

S-MOVE of ``radiation_dialog.view_factor_patch_types`` (radiation_dialog.py
keeps a one-line re-export, so the picker call there is unchanged).

R5 (2026-10-24). The view-factor patch picker listed WALL boundaries only.
In OpenFOAM v13 the patches that exchange radiation are every patch whose qr
is a fixedValue type (viewFactorsGen.C:377), and the product writes qr as
greyDiffusiveRadiationViewFactor -- a fixedValue -- on every inlet, outlet and
opening as well as on walls (openfoam/boundary_conditions/radiation_qr.py).
faceAgglomerate agglomerates any non-coupled patch named in viewFactorsDict
(faceAgglomerate.C:84-97), and every patch it is not given stays at its fine
faces. So an opening took part in the exchange while the picker refused to
list it, and could never be coarsened. Constraint and coupled patches (empty,
symmetry, wedge, cyclic, ...) carry no fixedValue qr and stay out.
"""
from __future__ import annotations


def view_factor_patch_types():
    """BoundaryType members whose qr the writer emits as a view-factor fixedValue."""
    from foamflow.openfoam.boundary_conditions.radiation_qr import greyDiffusiveViewFactorTypes
    return greyDiffusiveViewFactorTypes()


def participating_patches(region: str) -> list:
    """``[(bcid, name, type)]`` of ``region``'s boundaries whose type takes part
    in the view-factor exchange, in database order -- the rows the patch picker
    lists for that region (BoundaryDB.getBoundarySelectorItems(types=...))."""
    from foamflow.coredb import coredb
    types = {t.value for t in view_factor_patch_types()}
    return [(str(bcid), name, ptype)
            for bcid, name, ptype in coredb.CoreDB().getBoundaryConditions(region)
            if ptype in types]


__all__ = ['participating_patches', 'view_factor_patch_types']
