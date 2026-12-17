# -*- coding: utf-8 -*-
"""Species-transport decisions, one function each (T8-S9: RX1-009, RX1-010, RX1-011).

Each is read by every place that used to decide the same thing on its own:

* ``explicit_model_refusal`` -- is an explicit thermophysical transport model
  registered for the regime v13 will consult? Read by the species operation at
  save (commands/models/species_combustion.py ``refusal``) and by the
  generation validator (validation/species_combustion_validator.py).
* ``default_mode_refusal`` -- does a species save in "Use OpenFOAM Default"
  mode change a setting only the explicit dictionary carries? Read by the
  species operation at save.
* ``file_written`` -- is ``constant/thermophysicalTransport`` written for a
  region? Read by every adapter that writes it (fluid, single_phase_energy,
  multicomponent_fluid).
* ``missing_binary_pairs`` -- the pairs a binary-pair table lacks. Read by the
  generation validator and by the thermophysicalTransport writer.

v13 truth: OpenFOAM-13 (tag 20260212),
src/ThermophysicalTransportModels/fluidMulticomponentThermo/
fluidMulticomponentThermophysicalTransportModels.C:43-52 (laminar: Fourier,
unityLewisFourier, FickianFourier, MaxwellStefanFourier), :60-69 (RAS:
eddyDiffusivity, unityLewisEddyDiffusivity, nonUnityLewisEddyDiffusivity,
FickianEddyDiffusivity), :77-83 (LES: eddyDiffusivity,
unityLewisEddyDiffusivity, nonUnityLewisEddyDiffusivity); the absent file is
v13's default (laminar unityLewisFourier, RAS/LES unityLewisEddyDiffusivity).
"""
from __future__ import annotations

from typing import Optional

DEFAULT_MODE = 'openfoamDefault'
EXPLICIT = 'explicit'

_REGISTRATION = ('src/ThermophysicalTransportModels/fluidMulticomponentThermo/'
                 'fluidMulticomponentThermophysicalTransportModels.C')

# The settings only the explicit dictionary carries (the species dialog's
# "Diffusion & Schmidt Number" group, greyed in default mode, FF-0063).
EXPLICIT_ONLY_KEYS = ('diffusionModel', 'mixtureDiffusionCoefficients', 'thermalDiffusion')


def current_regime() -> str:
    """The table v13 consults for the case's turbulence setting (FF-0087's one mapping)."""
    from foamflow.coredb.species_combustion_model_db import thermophysicalSimulationType
    from foamflow.coredb.turbulence_model_db import TurbulenceModelsDB
    return thermophysicalSimulationType(TurbulenceModelsDB.getModel())


def explicit_model_refusal(model, regime: str) -> Optional[str]:
    """RX1-009: None when ``model`` is a multicomponent model v13 registers for ``regime``."""
    from foamflow.coredb.species_combustion_model_db import MULTICOMPONENT_TRANSPORT_MODELS
    valid = MULTICOMPONENT_TRANSPORT_MODELS[regime]
    if model in valid:
        return None
    return (f"The thermophysical transport model '{model}' is not registered for simulationType '{regime}' "
            f"(the current turbulence setting). OpenFOAM v13 looks the model up in that regime's table only "
            f"({_REGISTRATION}:43-83) and a miss stops the run. Choose one of: {', '.join(valid)}; or change the "
            f"turbulence model; or set Transport File Mode to 'Use OpenFOAM Default'.")


def _same(key, given, stored) -> bool:
    if key in ('mixtureDiffusionCoefficients', 'thermalDiffusion'):
        return bool(given) == bool(stored)
    return (given or '') == (stored or '')


def default_mode_refusal(transport: dict, stored: dict) -> Optional[tuple]:
    """RX1-010: ``(key, message)`` when a save in default mode changes a setting
    that only the explicit dictionary carries, else None.

    In "Use OpenFOAM Default" no thermophysicalTransport file is written for a
    mixture region and v13 selects its own model, so such a change would be
    stored and never reach the case. A value equal to the stored one (the
    dialog sends its greyed controls unchanged) is accepted."""
    transport = transport or {}
    mode = transport.get('thermophysicalTransportMode') or stored.get('thermophysicalTransportMode') or DEFAULT_MODE
    if mode == EXPLICIT:
        return None
    for key in EXPLICIT_ONLY_KEYS:
        if key in transport and not _same(key, transport[key], stored.get(key)):
            return (key, f"'{key}' applies only when Transport File Mode is 'Write Explicit Dictionary'. In "
                         f"'Use OpenFOAM Default' no constant/thermophysicalTransport is written for a mixture "
                         f"region and OpenFOAM v13 uses its default model (laminar unityLewisFourier, RAS/LES "
                         f"unityLewisEddyDiffusivity), so the value would be stored and never used. Set "
                         f"thermophysicalTransportMode to 'explicit' with a model that reads it, or leave "
                         f"'{key}' unchanged.")
    return None


def _region_is_mixture(rname) -> bool:
    try:
        from foamflow.base.material.material import MaterialType
        from foamflow.coredb.material_db import MaterialDB
        from foamflow.coredb.region_db import RegionDB
        mid = RegionDB.getMaterial(rname)
        return bool(mid) and MaterialDB.getType(mid) == MaterialType.MIXTURE
    except (LookupError, ValueError, TypeError, AttributeError):
        return False


def file_written(rname) -> bool:
    """RX1-010: constant/thermophysicalTransport is written for ``rname``.

    A mixture region gets it only in explicit mode: "Use OpenFOAM Default"
    means no file, and v13's default model (multicomponent_fluid's rule, now
    every adapter's). A single-component region always gets its
    Fourier/eddyDiffusivity file, as before."""
    from foamflow.coredb.species_combustion_model_db import SpeciesCombustionModelDB
    params = SpeciesCombustionModelDB.getSpeciesTransportParams()
    if params.get('thermophysicalTransportMode', DEFAULT_MODE) == EXPLICIT:
        return True
    return not _region_is_mixture(rname)


def missing_binary_pairs(species_names, pairs) -> list:
    """RX1-011: the 'a-b' pairs (self pairs too, FA-RD-14) a binary table lacks.

    v13 Fickian reads D for every pair when mixtureDiffusionCoefficients is no
    (Fickian.C:204-239, "Binary mass diffusion coefficient for pair ... not
    provided" at :238), and MaxwellStefan likewise reads every j >= i
    (fluid/laminar/MaxwellStefan/MaxwellStefan.C:412-445)."""
    names = list(species_names)
    pairs = pairs or {}
    missing = []
    for i in range(len(names)):
        for j in range(i, len(names)):
            if f'{names[i]}-{names[j]}' not in pairs and f'{names[j]}-{names[i]}' not in pairs:
                missing.append(f'{names[i]}-{names[j]}')
    return missing


# -- R11.17 v2, FF-1119d (owner yes 2026-12-16), appended so that no cited line moves.
# A single-component laminar region gets NO constant/thermophysicalTransport by default: v13 then selects
# unityLewisFourier itself (src/ThermophysicalTransportModels/fluid/laminar/laminarThermophysicalTransportModel/
# laminarThermophysicalTransportModel.C:105-116, "Selecting default laminar thermophysical transport model"),
# as the stock tutorials without the file do. Fourier (q = -kappa grad T, Fourier.C:100-146) stays a choice
# (Models > Turbulence, laminar, "Laminar Heat Transfer") and is then written, as blockedChannel and
# CHT/heatExchanger (porous) ship it. Turbulent single-component regions keep eddyDiffusivity + the stored
# Prt, the model every v13 RAS tutorial that ships the file names; mixture regions keep RX1-010.
LAMINAR_MODEL_XPATH = '/models/turbulenceModels/thermal/laminarThermophysicalTransportModel'
LAMINAR_DEFAULT = DEFAULT_MODE          # no file: v13 unityLewisFourier
LAMINAR_FOURIER = 'Fourier'
LAMINAR_MODELS = (LAMINAR_DEFAULT, LAMINAR_FOURIER)


def laminar_model(db=None) -> str:
    """The stored laminar single-component choice; an absent leaf is the v13 default."""
    from foamflow.coredb import coredb
    db = db or coredb.CoreDB()
    if db.exists(LAMINAR_MODEL_XPATH):
        value = (db.getValue(LAMINAR_MODEL_XPATH) or '').strip()
        if value in LAMINAR_MODELS:
            return value
    return LAMINAR_DEFAULT


def set_laminar_model(db, value) -> None:
    """Store the choice; the leaf is created only when a non-default value is set (or it already exists)."""
    value = (value or LAMINAR_DEFAULT).strip()
    if value not in LAMINAR_MODELS:
        raise ValueError(f"laminar thermophysical transport must be one of {', '.join(LAMINAR_MODELS)}, "
                         f"not {value!r}")
    if db.exists(LAMINAR_MODEL_XPATH):
        db.setValue(LAMINAR_MODEL_XPATH, value)
    elif value != LAMINAR_DEFAULT:
        parent, name = LAMINAR_MODEL_XPATH.rsplit('/', 1)
        db.addElementFromString(parent, f'<{name} xmlns="https://foamflow.org">{value}</{name}>')


def region_regime(rname) -> str:
    """The momentumTransport table v13 consults for ``rname``: the case's regime (one table for the case)."""
    return current_regime()


def laminar_writes_fourier(rname, db=None) -> bool:
    """FF-1119d: the single-component laminar model the writer emits is Fourier only when chosen."""
    return laminar_model(db) == LAMINAR_FOURIER


_file_written_before_ff1119d = file_written


def file_written(rname) -> bool:  # noqa: F811
    """RX1-010 plus FF-1119d: a single-component LAMINAR region gets no file (v13 default unityLewisFourier)
    unless Fourier is chosen; mixture regions (RX1-010 modes) and turbulent regions are unchanged."""
    if not _file_written_before_ff1119d(rname):
        return False
    if _region_is_mixture(rname) or region_regime(rname) != 'laminar':
        return True
    return laminar_model() == LAMINAR_FOURIER


file_written.__wrapped__ = _file_written_before_ff1119d
