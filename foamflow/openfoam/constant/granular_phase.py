# -*- coding: utf-8 -*-
"""Shared reader/builder for kinetic-theory granular phase configuration.

A gas-solid fluidised bed adds a dispersed *solid* phase whose momentum
transport is governed by kinetic theory of granular flow.  The settings are
persisted under the dispersed phase's pair element:

    <region>/phaseInteractions/interactionModels/eulerEuler/pairs
        /pair[dispersed="<mid>"]/granular/...

This helper centralises reading those settings (with tutorial-matching
defaults) and turning them into the OpenFOAM v13 dictionary fragments consumed
by :class:`MomentumTransportPhase` (constant/momentumTransport.<phase>) and
:class:`PhasePropertiesEuler` (constant/phaseProperties).
"""
from __future__ import annotations

from foamflow.coredb.coredb import CoreDB; from foamflow.openfoam.generation_report import writer_fault
from foamflow.coredb.region_db import RegionDB
from foamflow.openfoam.v13.multiphase_options import MultiphaseOptionsRegistry


def _granular_defaults() -> dict:
    try:
        return MultiphaseOptionsRegistry.instance().euler_options().get('granular', {}) or {}
    except Exception:
        return {}


def defaultPhasePressureCoeffs() -> dict:
    """The three coefficients v13's ``phasePressureModel`` reads with no default.

    ``phasePressureModel.C`` looks up ``preAlphaExp`` / ``expMax`` / ``g0`` in
    its member-initialiser list, so an omitted ``phasePressureCoeffs`` is fatal
    at construction rather than merely un-defaulted.  The values come from the
    granular block of ``resources/configurations/openfoam_v13_multiphase_options
    .yaml`` (``granular.phasePressureCoeffs``); the literals below are the same
    numbers, kept only for the case where that file cannot be read.
    """
    defaults = _granular_defaults().get('phasePressureCoeffs', {}) or {}
    result = {}
    for name, value in defaults.items():
        try:
            result[name] = float(value)
        except (TypeError, ValueError):
            result[name] = value
    return result or {'preAlphaExp': 500.0, 'expMax': 1000.0, 'g0': 1000.0}


_NS = 'https://foamflow.org'

# Leaf settings stored directly under <granular>.
_SCALAR_KEYS = (
    'enabled', 'alphaMax', 'e', 'alphaMinFriction', 'residualAlpha', 'equilibrium',
    'granularViscosityModel', 'granularConductivityModel', 'granularPressureModel',
    'radialModel', 'frictionalStressModel',
    # Wall-interaction coefficient for the JohnsonJacksonParticleSlip /
    # JohnsonJacksonParticleTheta wall BCs (default 0.01, cf. fluidisedBed).
    'specularityCoefficient',
    # MA-026: kineticTheoryModel.C:92-94 lookupOrDefault("continuousPhase", word::null).
    'continuousPhase', 'L',  # L: AUD-115, HrenyaSinclair*.C:72
    # FA-A19-3: kineticTheory (default) or phasePressure (phasePressureModel.C:54-60).
    'model',
)
GRANULAR_MODELS = ('kineticTheory', 'phasePressure')


def applyGranular(db, pair_xpath: str, values: dict) -> None:
    """Persist (or replace) the <granular> block under a dispersed phase's pair.

    ``values`` may carry the scalar keys in ``_SCALAR_KEYS`` plus nested
    ``frictional`` and ``phasePressure`` dicts.  The pair element must already
    exist (created by ``RegionDB.ensurePhaseInteractionModels``).
    """
    granular_xpath = pair_xpath + '/granular'
    if db.exists(granular_xpath):
        db.removeElement(granular_xpath)

    def esc(v):
        return str(v).replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')

    parts = [f'<granular xmlns="{_NS}">']
    for key in _SCALAR_KEYS:
        if key in values and values[key] is not None and str(values[key]) != '':
            parts.append(f'<{key}>{esc(values[key])}</{key}>')
    for block in ('frictional', 'phasePressure'):
        sub = values.get(block) or {}
        if sub:
            parts.append(f'<{block}>')
            for name, val in sub.items():
                if val is not None and str(val) != '':
                    parts.append(f'<{name}>{esc(val)}</{name}>')
            parts.append(f'</{block}>')
    parts.append('</granular>')
    db.addElementFromString(pair_xpath, ''.join(parts))


def removeGranular(db, pair_xpath: str) -> None:
    granular_xpath = pair_xpath + '/granular'
    if db.exists(granular_xpath):
        db.removeElement(granular_xpath)


class GranularPhaseConfig:
    """Granular kinetic-theory settings for a single dispersed solid phase."""

    def __init__(self, rname: str, mid: str, pair_xpath: str):
        self._db = CoreDB()
        self._rname = rname
        self._mid = mid
        self._base = pair_xpath + '/granular'
        self._defaults = _granular_defaults()

    # -- discovery ---------------------------------------------------------

    @classmethod
    def pairsBase(cls, rname: str) -> str:
        # Single-region cases have rname '' — RegionDB.getXPath('') produces a
        # [name=""] predicate that does not match the empty <name/> element, so
        # use the predicate-free region path for the default region.
        base = RegionDB.getXPath(rname) if rname else '/regions/region'
        return base + '/phaseInteractions/interactionModels/eulerEuler/pairs'

    @classmethod
    def forDispersedPhase(cls, rname: str, mid) -> 'GranularPhaseConfig | None':
        """Return a config if the dispersed phase ``mid`` has granular enabled.

        ``rname`` may be '' (the default single region) — do NOT treat that as
        missing, or every single-region granular case resolves to no config.
        """
        if mid in (None, ''):
            return None
        db = CoreDB()
        pair_xpath = cls.pairsBase(rname) + f'/pair[dispersed="{mid}"]'
        enabled_xpath = pair_xpath + '/granular/enabled'
        if not db.exists(enabled_xpath):
            return None
        if db.getValue(enabled_xpath) != 'true':
            return None
        return cls(rname, str(mid), pair_xpath)

    @classmethod
    def kineticTheoryFor(cls, rname: str, mid) -> 'GranularPhaseConfig | None':
        """FA-A19-3: the config only when the granular model is kinetic theory (Theta, wall laws)."""
        cfg = cls.forDispersedPhase(rname, mid)
        return cfg if cfg is not None and cfg.model == 'kineticTheory' else None

    @classmethod
    def hasKineticTheoryPhase(cls, rname: str) -> bool:
        return any(cfg.model == 'kineticTheory' for cfg in cls.granularPhases(rname))

    @classmethod
    def granularPhases(cls, rname: str) -> 'list[GranularPhaseConfig]':
        """Return granular configs for every dispersed phase that has one enabled."""
        configs = []
        try:
            secondaries = RegionDB.getSecondaryMaterials(rname)
        except Exception as exc:
            writer_fault('granular_phase.granularPhases', exc); secondaries = []
        for mid in secondaries:
            cfg = cls.forDispersedPhase(rname, mid)
            if cfg is not None:
                configs.append(cfg)
        return configs

    @classmethod
    def hasGranularPhase(cls, rname: str) -> bool:
        return bool(cls.granularPhases(rname))

    # -- value access ------------------------------------------------------

    def _value(self, key: str, default: str) -> str:
        xpath = f'{self._base}/{key}'
        return self._db.getValue(xpath) if self._db.exists(xpath) else default

    def _coeff_default(self, name: str) -> str:
        return str(self._defaults.get('coefficients', {}).get(name, ''))

    def _number(self, value):
        try:
            return float(value)
        except (TypeError, ValueError):
            return value

    @property
    def model(self) -> str:
        value = self._value('model', 'kineticTheory')
        return value if value in GRANULAR_MODELS else 'kineticTheory'

    @property
    def alphaMax(self):
        return self._number(self._value('alphaMax', self._coeff_default('alphaMax') or '0.62'))

    @property
    def residualAlpha(self):
        return self._number(self._value('residualAlpha', self._coeff_default('residualAlpha') or '1e-4'))

    # -- dictionary fragments ---------------------------------------------

    def momentumTransportData(self) -> dict:
        """Build the constant/momentumTransport.<phase> data for kinetic theory or phasePressure."""
        if self.model == 'phasePressure':  # FA-A19-3: tutorials/multiphaseEuler/pipeBend momentumTransport.particles
            return {'simulationType': 'RAS', 'RAS': {
                'model': 'phasePressure', 'turbulence': 'on',
                'phasePressureCoeffs': self.phasePressureCoeffs()}}
        frictional_model = self._value('frictionalStressModel', 'JohnsonJacksonSchaeffer')

        coeffs = {
            'equilibrium': self._value('equilibrium', str(self._defaults.get('equilibrium', {}).get('default', 'off'))),
            'e': self._number(self._value('e', self._coeff_default('e') or '0.8')),
            'alphaMinFriction': self._number(
                self._value('alphaMinFriction', self._coeff_default('alphaMinFriction') or '0.5')),
            'residualAlpha': self.residualAlpha,
            'granularViscosityModel': self._value('granularViscosityModel', 'Gidaspow'),
            'granularConductivityModel': self._value('granularConductivityModel', 'Gidaspow'),
            'granularPressureModel': self._value('granularPressureModel', 'Lun'),
            'frictionalStressModel': frictional_model,
            'radialModel': self._value('radialModel', 'SinclairJackson'),
        }

        # Both Hrenya-Sinclair viscosity and conductivity constructors read the
        # particle correlation length L directly from kineticTheoryCoeffs.
        if ('HrenyaSinclair' in (coeffs['granularViscosityModel'],
                                 coeffs['granularConductivityModel'])):
            coeffs['L'] = self._number(self._value('L', '1e-3'))

        _cp = self._value('continuousPhase', '').strip()
        if _cp:
            coeffs['continuousPhase'] = _cp

        frictional_coeffs = self._frictionalCoeffs(frictional_model)
        if frictional_coeffs:
            coeffs[f'{frictional_model}Coeffs'] = frictional_coeffs

        ras = {
            'model': 'kineticTheory',
            'turbulence': 'on',
            'kineticTheoryCoeffs': coeffs,
        }
        return {'simulationType': 'RAS', 'RAS': ras}

    def _frictionalCoeffs(self, model: str) -> dict:
        spec = self._defaults.get('frictionalStressModels', {}).get(model, {})
        fields = spec.get('coefficients', {}) if isinstance(spec, dict) else {}
        result = {}
        for name, default in fields.items():
            result[name] = self._number(self._value(f'frictional/{name}', str(default)))
        return result

    def phasePressureCoeffs(self) -> dict:
        defaults = self._defaults.get('phasePressureCoeffs', {}) or defaultPhasePressureCoeffs()
        result = {}
        for name, default in defaults.items():
            result[name] = self._number(self._value(f'phasePressure/{name}', str(default)))
        return result
