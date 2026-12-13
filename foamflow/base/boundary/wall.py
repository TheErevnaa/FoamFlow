#!/usr/bin/env python
# -*- coding: utf-8 -*-

from dataclasses import dataclass, field
from uuid import UUID

from pandas import DataFrame

from foamflow.base.base import UUID_ZERO
from foamflow.base.boundary.boundary import TemperatureLayers
from foamflow.base.file_data_manager import FileDataManager
from foamflow.coredb.boundary_db import WallHeatTransferMode
from foamflow.coredb.libdb import E, nsmap


@dataclass
class WallHeatTransfer:
    mode: WallHeatTransferMode          = WallHeatTransferMode.ADIABATIC
    temperature: str                    = ''   # NEW-DF-X1: no v13 default (fixedValue 'value')
    heatFlux: str                       = ''  # DF-15: no v13 default
    temperatureDistributionName: UUID   = UUID_ZERO
    heatTransferCoefficient: str        = ''  # DF-15
    freeStreamTemperature: str          = ''  # DF-15
    externalEmissivity: str             = '0'
    commsDir: str                       = '${FOAM_CASE}/comms'
    couplingFile: str                   = 'data'
    initByExternal: str                 = 'true'
    wallLayers: TemperatureLayers       = field(default_factory=TemperatureLayers)

    temperatureDistribution: DataFrame  = None

    def update(self, new):
        self.mode = new.mode
        if new.mode == WallHeatTransferMode.THERMAL_BAFFLE_1D:
            self._baffle = dict(getattr(new, '_baffle', None) or _BAFFLE_DEFAULTS_DICT())
        if new.mode == WallHeatTransferMode.TEMPERATURE_PROFILE:  # GAP-V03-21
            self._profile = dict(getattr(new, '_profile', None) or _PROFILE_DEFAULTS_DICT())

        if new.mode in (WallHeatTransferMode.CONSTANT_TEMPERATURE, WallHeatTransferMode.SMOLUCHOWSKI_JUMP,
                        WallHeatTransferMode.THERMAL_BAFFLE_1D):
            self.temperature = new.temperature  # R2-fix C LWB-105: Twall of the jump too
        elif new.mode == WallHeatTransferMode.TEMPERATURE_DISTRIBUTION:
            if new.temperatureDistribution is not None:
                self.temperatureDistributionName = FileDataManager.putDataFrame(new.temperatureDistribution)
            self.temperatureDistribution = new.temperatureDistribution
        elif new.mode == WallHeatTransferMode.CONSTANT_HEAT_FLUX:
            self.heatFlux = new.heatFlux
        elif new.mode == WallHeatTransferMode.CONVECTION:
            self.heatTransferCoefficient = new.heatTransferCoefficient
            self.freeStreamTemperature = new.freeStreamTemperature
            self.externalEmissivity = new.externalEmissivity
            self.wallLayers.update(new.wallLayers)
        elif new.mode == WallHeatTransferMode.EXTERNAL_COUPLED:
            self.commsDir = new.commsDir
            self.couplingFile = new.couplingFile
            self.initByExternal = new.initByExternal
            self.temperature = new.temperature

    def toElement(self):
        return E('heatTransfer',
                    E('type', self.mode),
                    E('temperature', self.temperature),
                    E('heatFlux', self.heatFlux),
                    E('temperatureDistributionName', self.temperatureDistributionName),
                    E('heatTransferCoefficient', self.heatTransferCoefficient),
                    E('freeStreamTemperature', self.freeStreamTemperature),
                    E('externalEmissivity', self.externalEmissivity),
                    self.wallLayers.toElement(), *_smoluchowskiElements(self),
                    E('externalCoupled',
                        E('commsDir', self.commsDir),
                        E('file', self.couplingFile),
                        E('initByExternal', self.initByExternal)),
                    *_baffleElements(self), *_profileElements(self))

    @staticmethod
    def fromElement(e):
        ht = WallHeatTransfer(mode=WallHeatTransferMode(e.find('type', namespaces=nsmap).text),
                              temperature=e.find('temperature', namespaces=nsmap).text or '',
                              heatFlux=e.find('heatFlux', namespaces=nsmap).text or '',
                              temperatureDistributionName=UUID(e.find('temperatureDistributionName', namespaces=nsmap).text),
                              heatTransferCoefficient=e.find('heatTransferCoefficient', namespaces=nsmap).text or '',
                              freeStreamTemperature=e.find('freeStreamTemperature', namespaces=nsmap).text or '',
                              externalEmissivity=e.find('externalEmissivity', namespaces=nsmap).text,
                              wallLayers=TemperatureLayers.fromElement(e.find('wallLayers', namespaces=nsmap)))
        ext = e.find('externalCoupled', namespaces=nsmap)
        if ext is not None:
            ht.commsDir = ext.find('commsDir', namespaces=nsmap).text
            ht.couplingFile = ext.find('file', namespaces=nsmap).text
            ht.initByExternal = ext.find('initByExternal', namespaces=nsmap).text
        return _withProfile(_withBaffle(_withSmoluchowski(ht, e), e), e)


@dataclass
class Wall:
    heatTransfer: WallHeatTransfer = field(default_factory=WallHeatTransfer)

    @staticmethod
    def fromElement(e):
        return Wall(heatTransfer=WallHeatTransfer.fromElement(e.find('heatTransfer', namespaces=nsmap)))


# R2-fix C (LWB-105): the Smoluchowski jump could not be stored. update()
# dropped the wall temperature (Twall) for that mode, so it read back 300, and
# toElement() never wrote the optional <smoluchowskiJump> block, so a saved
# wall replaced its heatTransfer element without it. The block's values are
# carried through fromElement/toElement; absent, the schema defaults apply
# (accommodationCoeff 0.85, gamma 1.4, foamflow.cfg.xsd smoluchowskiJump).
_SMOLUCHOWSKI_DEFAULTS = (('accommodationCoeff', '0.85'), ('gamma', '1.4'))


def _withSmoluchowski(ht, e):
    sj = e.find('smoluchowskiJump', namespaces=nsmap) if e is not None else None
    if sj is not None:
        ht._smoluchowski = {
            k: (sj.find(k, namespaces=nsmap).text
                if sj.find(k, namespaces=nsmap) is not None else d)
            for k, d in _SMOLUCHOWSKI_DEFAULTS}
    return ht


def _smoluchowskiElements(ht):
    stored = getattr(ht, '_smoluchowski', None)
    if stored is None and ht.mode != WallHeatTransferMode.SMOLUCHOWSKI_JUMP:
        return []
    values = dict(_SMOLUCHOWSKI_DEFAULTS)
    values.update(stored or {})
    return [E('smoluchowskiJump', *(E(k, values[k]) for k, _ in _SMOLUCHOWSKI_DEFAULTS))]


# GG-007: optional <thermalBaffle1D> block (compressible::thermalBaffle1D), carried
# through fromElement/toElement exactly as the Smoluchowski block is.
BAFFLE_LEAVES = (('role', 'master'), ('thickness', '0.005'), ('qs', '0'), ('kappa', '1'),
                 ('Cv', '10'), ('hf', '0'), ('molWeight', '20'), ('rho', '10'))


def _BAFFLE_DEFAULTS_DICT():
    return dict(BAFFLE_LEAVES)


def _withBaffle(ht, e):
    b = e.find('thermalBaffle1D', namespaces=nsmap) if e is not None else None
    if b is not None:
        ht._baffle = {k: (b.find(k, namespaces=nsmap).text
                          if b.find(k, namespaces=nsmap) is not None else d)
                      for k, d in BAFFLE_LEAVES}
    return ht


def _baffleElements(ht):
    stored = getattr(ht, '_baffle', None)
    if stored is None and ht.mode != WallHeatTransferMode.THERMAL_BAFFLE_1D:
        return []
    values = _BAFFLE_DEFAULTS_DICT()
    values.update(stored or {})
    return [E('thermalBaffle1D', *(E(k, values[k]) for k, _ in BAFFLE_LEAVES))]

# GAP-V03-21: optional <temperatureProfile> block (fixedProfile, OpenFOAM 13
# fixedProfileFvPatchField.C:39-56), carried through fromElement/toElement as the
# baffle block is. `values` holds the (distance, T) rows flattened: d0 T0 d1 T1 ...
_PROFILE_LEAVES = (('origin', '0'), ('direction', '1 0 0'), ('values', ''))


def _PROFILE_DEFAULTS_DICT():
    return dict(_PROFILE_LEAVES)


def _withProfile(ht, e):
    p = e.find('temperatureProfile', namespaces=nsmap) if e is not None else None
    if p is not None:
        d = p.find('direction', namespaces=nsmap)
        ht._profile = {
            'origin': p.find('origin', namespaces=nsmap).text or '0',
            'direction': ' '.join(d.find(c, namespaces=nsmap).text for c in 'xyz'),
            'values': p.find('values', namespaces=nsmap).text or ''}
    return ht


def _profileElements(ht):
    stored = getattr(ht, '_profile', None)
    if stored is None and ht.mode != WallHeatTransferMode.TEMPERATURE_PROFILE:
        return []
    values = _PROFILE_DEFAULTS_DICT()
    values.update(stored or {})
    x, y, z = values['direction'].split()
    return [E('temperatureProfile', E('origin', values['origin']),
              E('direction', E('x', x), E('y', y), E('z', z)), E('values', values['values']))]


# ------------------------------------------------------- BND2 phase 3 (owner, 2026-11-19; module tail)
# accommodationCoeff is a v13 entry with no default (smoluchowskiJumpTFvPatchScalarField.C:47), so the
# template now stores it empty: an empty stored leaf reads as '' (lxml gives None for its text), and a
# block with no stored leaf starts it blank, not at FoamFlow's former 0.85.
_SMOLUCHOWSKI_DEFAULTS = (('accommodationCoeff', ''), ('gamma', '1.4'))


def _smoluchowskiElements(ht):      # noqa: F811
    stored = getattr(ht, '_smoluchowski', None)
    if stored is None and ht.mode != WallHeatTransferMode.SMOLUCHOWSKI_JUMP:
        return []
    values = dict(_SMOLUCHOWSKI_DEFAULTS)
    values.update({k: v for k, v in (stored or {}).items() if v is not None})
    return [E('smoluchowskiJump', *(E(k, values[k] or '') for k, _ in _SMOLUCHOWSKI_DEFAULTS))]
