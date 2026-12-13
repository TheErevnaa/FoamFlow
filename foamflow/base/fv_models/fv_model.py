#!/usr/bin/env python
# -*- coding: utf-8 -*-

from dataclasses import dataclass, field


@dataclass
class FvModel:
    entry_name: str
    model_type: str
    enabled: bool = True
    required_libs: list[str] = field(default_factory=list)

    def to_openfoam_dict(self) -> dict:
        data = {'type': self.model_type}
        if self.required_libs:
            data['libs'] = list(self.required_libs)
        return data


@dataclass
class VoFCavitation(FvModel):
    model: str = 'SchnerrSauer'
    liquid: str = 'water'
    pSat: str = '2300'
    schnerrSauer: dict = field(default_factory=dict)
    kunz: dict = field(default_factory=dict)
    merkle: dict = field(default_factory=dict)
    coeff_style: str = 'allModelCoeffs'

    def __init__(self, *, entry_name='VoFCavitation', model_type='VoFCavitation',
                 model='SchnerrSauer', liquid='water', pSat='2300',
                 schnerrSauer=None, kunz=None, merkle=None, saito=None,
                 coeff_style='allModelCoeffs', enabled=True):
        super().__init__(entry_name=entry_name, model_type=model_type, enabled=enabled)
        self.model = model
        self.liquid = liquid
        self.pSat = pSat
        self.schnerrSauer = schnerrSauer or {}
        self.kunz = kunz or {}
        self.merkle = merkle or {}
        self.saito = saito or {}
        self.coeff_style = coeff_style

    def to_openfoam_dict(self) -> dict:
        data = super().to_openfoam_dict()
        data['model'] = self.model
        if self.coeff_style == 'flatSelected':
            data['liquid'] = self.liquid
            data['pSat'] = self.pSat
            if self.model == 'SchnerrSauer':
                data['n'] = self.schnerrSauer.get('n', self.schnerrSauer.get('bubbleNumberDensity', '1.6e+13'))
                data['dNuc'] = self.schnerrSauer.get('dNuc', self.schnerrSauer.get('bubbleDiameter', '2.0e-06'))
                data['Cc'] = self.schnerrSauer.get('Cc', self.schnerrSauer.get('condensationCoefficient', '1'))
                data['Cv'] = self.schnerrSauer.get('Cv', self.schnerrSauer.get('evaporationCoefficient', '1'))
            elif self.model == 'Kunz':
                data['UInf'] = self.kunz.get('UInf', self.kunz.get('freeStreamVelocity', '20.0'))
                data['tInf'] = self.kunz.get('tInf', self.kunz.get('meanFlowTimeScale', '0.005'))
                data['Cc'] = self.kunz.get('Cc', self.kunz.get('condensationCoefficient', '1000'))
                data['Cv'] = self.kunz.get('Cv', self.kunz.get('evaporationCoefficient', '1000'))
            elif self.model == 'Merkle':
                data['UInf'] = self.merkle.get('UInf', self.merkle.get('freeStreamVelocity', '20.0'))
                data['tInf'] = self.merkle.get('tInf', self.merkle.get('meanFlowTimeScale', '0.005'))
                data['Cc'] = self.merkle.get('Cc', self.merkle.get('condensationCoefficient', '80'))
                data['Cv'] = self.merkle.get('Cv', self.merkle.get('evaporationCoefficient', '1e-03'))
            elif self.model == 'Saito':
                # Saito.C:44-47 reads all four unconditionally; omitting any one
                # is "keyword <X> is undefined in SaitoCoeffs". Ca carries
                # dimensions 1/length.
                data['Ca'] = self.saito.get('Ca', '0.1')
                data['Cv'] = self.saito.get('Cv', '1')
                data['Cc'] = self.saito.get('Cc', '1')
                data['alphaNuc'] = self.saito.get('alphaNuc', '1e-3')
            return data

        data['KunzCoeffs'] = {
            'pSat': self.pSat,
            'liquid': self.liquid,
            'UInf': self.kunz.get('UInf', self.kunz.get('freeStreamVelocity', '20.0')),
            'tInf': self.kunz.get('tInf', self.kunz.get('meanFlowTimeScale', '0.005')),
            'Cc': self.kunz.get('Cc', self.kunz.get('condensationCoefficient', '1000')),
            'Cv': self.kunz.get('Cv', self.kunz.get('evaporationCoefficient', '1000')),
        }
        data['MerkleCoeffs'] = {
            'pSat': self.pSat,
            'liquid': self.liquid,
            'UInf': self.merkle.get('UInf', self.merkle.get('freeStreamVelocity', '20.0')),
            'tInf': self.merkle.get('tInf', self.merkle.get('meanFlowTimeScale', '0.005')),
            'Cc': self.merkle.get('Cc', self.merkle.get('condensationCoefficient', '80')),
            'Cv': self.merkle.get('Cv', self.merkle.get('evaporationCoefficient', '1e-03')),
        }
        data['SchnerrSauerCoeffs'] = {
            'pSat': self.pSat,
            'liquid': self.liquid,
            'n': self.schnerrSauer.get('n', self.schnerrSauer.get('bubbleNumberDensity', '1.6e+13')),
            'dNuc': self.schnerrSauer.get('dNuc', self.schnerrSauer.get('bubbleDiameter', '2.0e-06')),
            'Cc': self.schnerrSauer.get('Cc', self.schnerrSauer.get('condensationCoefficient', '1')),
            'Cv': self.schnerrSauer.get('Cv', self.schnerrSauer.get('evaporationCoefficient', '1')),
        }
        # Only when selected: Saito is registered by the COMPRESSIBLE cavitation
        # library, so writing SaitoCoeffs into an incompressible case's
        # all-models block would put a keyword there the solver cannot resolve.
        if self.model == 'Saito':
            data['SaitoCoeffs'] = {
                'pSat': self.pSat,
                'liquid': self.liquid,
                'Ca': self.saito.get('Ca', '0.1'),
                'Cv': self.saito.get('Cv', '1'),
                'Cc': self.saito.get('Cc', '1'),
                'alphaNuc': self.saito.get('alphaNuc', '1e-3'),
            }
        return data


class CompressibleVoFCavitation(VoFCavitation):
    def __init__(self, **kwargs):
        kwargs.setdefault('model_type', 'compressible::VoFCavitation')
        kwargs.setdefault('coeff_style', 'flatSelected')
        super().__init__(**kwargs)


@dataclass
class MultiphaseEulerCavitation(FvModel):
    """v13 ``multiphaseEuler::cavitation`` fvModel.

    Used by Euler hydrofoil-style cavitation cases. The coefficient block is
    flat and selected-model-only, unlike the legacy VoF cavitation dictionaries.
    """
    phases: str = '(liquid gas)'
    model: str = 'Kunz'
    pSat: str = '2300'
    kunz: dict = field(default_factory=dict)

    def __init__(self, *, entry_name='cavitation', phases='(liquid gas)',
                 model='Kunz', pSat='2300', kunz=None, enabled=True,
                 schnerrSauer=None, merkle=None, saito=None):
        super().__init__(entry_name=entry_name, model_type='multiphaseEuler::cavitation',
                         enabled=enabled,
                         required_libs=['"libmultiphaseEulerFvModels.so"'])
        self.phases = phases
        self.model = model
        self.pSat = pSat
        self.kunz = kunz or {}
        self.schnerrSauer = schnerrSauer or {}
        self.merkle = merkle or {}
        self.saito = saito or {}

    def to_openfoam_dict(self) -> dict:
        data = super().to_openfoam_dict()
        data.update({
            'phases': self.phases,
            'energySemiImplicit': 'no',
            'model': self.model,
            'pSat': self.pSat,
        })
        if self.model == 'Kunz':
            data.update({
                'UInf': self.kunz.get('UInf', self.kunz.get('freeStreamVelocity', '20.0')),
                'tInf': self.kunz.get('tInf', self.kunz.get('meanFlowTimeScale', '0.005')),
                'Cc': self.kunz.get('Cc', self.kunz.get('condensationCoefficient', '1000')),
                'Cv': self.kunz.get('Cv', self.kunz.get('evaporationCoefficient', '1000')),
            })
        elif self.model in ('SchnerrSauer', 'Merkle', 'Saito'):
            # FA-A19-8: compressible cavitation models read their four
            # coefficients as mandatory from this dict (cavitationModelNew.C:59
            # optionalSubDict, SchnerrSauer.C:61-64, Merkle.C, Saito.C). Reuse
            # the flat selected-model block of the VoF writer.
            flat = VoFCavitation(
                model=self.model, pSat=self.pSat, schnerrSauer=self.schnerrSauer,
                merkle=self.merkle, saito=self.saito,
                coeff_style='flatSelected').to_openfoam_dict()
            for key in ('n', 'dNuc', 'UInf', 'tInf', 'Ca', 'alphaNuc', 'Cv', 'Cc'):
                if key in flat:
                    data[key] = flat[key]
        return data


@dataclass
class VoFTurbulenceDamping(FvModel):
    delta: str = '1e-4'

    def __init__(self, *, delta='1e-4', enabled=True, compressible=True):  # FA-RL1-9: incompressibleVoF VoFTurbulenceDamping.H:124
        super().__init__('turbulenceDamping', 'compressible::VoFTurbulenceDamping' if compressible else 'VoFTurbulenceDamping', enabled)
        self.delta = delta

    def to_openfoam_dict(self) -> dict:
        data = super().to_openfoam_dict()
        data['delta'] = self.delta
        return data


@dataclass
class PhaseLimitStabilisation(FvModel):
    field: str = 'sigma.liquid'
    rate: str = 'rLambda.liquid'
    residualAlpha: str = '5e-3'

    def __init__(self, *, field='sigma.liquid', rate='rLambda.liquid', residualAlpha='5e-3', enabled=True):
        super().__init__('stabilisation', 'phaseLimitStabilisation', enabled)
        self.field = field
        self.rate = rate
        self.residualAlpha = residualAlpha

    def to_openfoam_dict(self) -> dict:
        data = super().to_openfoam_dict()
        data.update({'field': self.field, 'rate': self.rate, 'residualAlpha': self.residualAlpha})
        return data


class ZeroDimensionalFixedPressure(FvModel):
    """v13 zeroDimensionalFixedPressure: constant-pressure 0-D reactor source
    (chemFoam-style nc7h16 tutorial). No coefficients."""

    def __init__(self, *, entry_name='zeroDimensionalFixedPressure1', enabled=True):
        super().__init__(entry_name, 'zeroDimensionalFixedPressure', enabled)


@dataclass
class OUForce(FvModel):
    sigma: str = '0.090295'
    alpha: str = '0.81532'
    kUpper: str = '10'
    kLower: str = '7'

    def __init__(self, *, sigma='0.090295', alpha='0.81532', kUpper='10', kLower='7', enabled=True):
        super().__init__('OUForce', 'OUForce', enabled, ['"librandomProcesses.so"'])
        self.sigma = sigma
        self.alpha = alpha
        self.kUpper = kUpper
        self.kLower = kLower

    def to_openfoam_dict(self) -> dict:
        data = super().to_openfoam_dict()
        data.update({'sigma': self.sigma, 'alpha': self.alpha, 'kUpper': self.kUpper, 'kLower': self.kLower})
        return data


@dataclass
class VolumeBlockage(FvModel):
    volumePhase: str = 'volume'

    def __init__(self, *, entry_name='volumeBlockage', volumePhase='volume', enabled=True):
        super().__init__(entry_name, 'volumeBlockage', enabled)
        self.volumePhase = volumePhase

    def to_openfoam_dict(self) -> dict:
        data = super().to_openfoam_dict()
        data['volumePhase'] = self.volumePhase
        return data


@dataclass
class SolidThermalEquilibrium(FvModel):
    solidPhase: str = 'solid'

    def __init__(self, *, solidPhase='solid', enabled=True):
        super().__init__('solidThermalEquilibrium', 'solidThermalEquilibrium', enabled)
        self.solidPhase = solidPhase

    def to_openfoam_dict(self) -> dict:
        data = super().to_openfoam_dict()
        data['solidPhase'] = self.solidPhase
        return data


@dataclass
class VolumeSource(FvModel):
    cellZone: str = 'all'
    volumetricFlowRate: str = '0'

    def __init__(self, *, cellZone='all', volumetricFlowRate='0', enabled=True):
        super().__init__('volumeSource', 'volumeSource', enabled)
        self.cellZone = cellZone
        self.volumetricFlowRate = volumetricFlowRate

    def to_openfoam_dict(self) -> dict:
        data = super().to_openfoam_dict()
        data.update({'cellZone': self.cellZone, 'volumetricFlowRate': self.volumetricFlowRate})
        return data


@dataclass
class MassSource(FvModel):
    """OpenFOAM Foundation v13 ``massSource`` fvModel.

    Injects mass into a cell zone. ``phase`` is emitted only for multiphase
    cases (multiphaseEuler / multicomponent); for single-phase it is omitted.
    Tutorial key order: type, phase, cellZone, massFlowRate.
    """
    cellZone: str = 'all'
    phase: str = ''
    massFlowRate: str = '0'

    def __init__(self, *, entry_name='massSource', cellZone='all', phase='',
                 massFlowRate='0', enabled=True):
        super().__init__(entry_name=entry_name, model_type='massSource', enabled=enabled)
        self.cellZone = cellZone
        self.phase = phase
        self.massFlowRate = massFlowRate

    def to_openfoam_dict(self) -> dict:
        data = super().to_openfoam_dict()
        if self.phase:
            data['phase'] = self.phase
        data.update({'cellZone': self.cellZone, 'massFlowRate': self.massFlowRate})
        return data


@dataclass
class PhaseTurbulenceStabilisation(FvModel):
    """v13 ``phaseTurbulenceStabilisation`` fvModel (multiphaseEuler wallBoiling /
    aeratedStirredTank). One entry per phase; damps turbulence where a phase
    inverts below ``alphaInversion``."""
    phase: str = 'gas'
    alphaInversion: str = '0.1'

    def __init__(self, *, entry_name='phaseTurbulenceStabilisation', phase='gas',
                 alphaInversion='0.1', enabled=True):
        super().__init__(entry_name=entry_name, model_type='phaseTurbulenceStabilisation',
                         enabled=enabled, required_libs=['"libmultiphaseEulerFvModels.so"'])
        self.phase = phase
        self.alphaInversion = alphaInversion

    def to_openfoam_dict(self) -> dict:
        data = super().to_openfoam_dict()
        data.update({'phase': self.phase, 'alphaInversion': self.alphaInversion})
        return data


@dataclass
class PhaseChange(FvModel):
    """v13 ``heatTransferLimitedPhaseChange`` fvModel (multiphaseEuler evaporation /
    condensation: steamInjection, wallBoiling). Emits the phase pair + a
    saturationTemperature sub-dict: constant, Antoine (A B C) or polynomial (C<8>)
    from saturationType / saturationValue / saturationCoeffs, or a full sub-dict
    (function1 table) through ``saturation``. See foamflow/base/saturation_models.py."""
    phases: str = '(steam water)'
    energySemiImplicit: str = 'yes'
    pressureImplicit: str = 'no'
    saturationType: str = 'constant'
    saturationValue: str = '372.76'

    def __init__(self, *, entry_name='phaseChange', phases='(steam water)',
                 energySemiImplicit='yes', pressureImplicit='no',
                 saturationType='constant', saturationValue='372.76',
                 saturation=None, model_type='heatTransferLimitedPhaseChange', enabled=True,
                 saturationCoeffs=None):
        super().__init__(entry_name=entry_name, model_type=model_type,
                         enabled=enabled, required_libs=['"libmultiphaseEulerFvModels.so"'])
        self.phases = phases
        self.energySemiImplicit = energySemiImplicit
        self.pressureImplicit = pressureImplicit
        self.saturationType = saturationType
        self.saturationValue = saturationValue
        # A full saturationTemperature sub-dict (e.g. a function1 table over a CSV —
        # wallBoiling family). Takes precedence over the constant type/value form.
        self.saturation = saturation
        # Antoine A/B/C and polynomial `coefficients` (ml-wsat, 06 plan 6.5).
        self.saturationCoeffs = dict(saturationCoeffs or {})

    def _saturation_dict(self):
        if self.saturation:
            return self.saturation
        from foamflow.base.saturation_models import saturation_temperature_dict
        return saturation_temperature_dict(
            self.saturationType, value=self.saturationValue, coeffs=self.saturationCoeffs)

    def to_openfoam_dict(self) -> dict:
        data = super().to_openfoam_dict()
        data.update({
            'phases': self.phases,
            'energySemiImplicit': self.energySemiImplicit,
            'pressureImplicit': self.pressureImplicit,
            'saturationTemperature': self._saturation_dict(),
        })
        return data


class RawFvModel(FvModel):
    """An fvModel carried as an already-structured dict body (e.g. a bedHeat
    semiImplicitSource with a nested Function1 scale). Emitted verbatim; keeps the
    plan structured (typed JSON) rather than a raw OpenFOAM text blob."""

    def __init__(self, *, entry_name, body, enabled=True):
        super().__init__(entry_name=entry_name, model_type=body.get('type', ''), enabled=enabled)
        self._body = body

    def to_openfoam_dict(self) -> dict:
        data = dict(self._body)
        # ``libs`` carried in a structured plan body as the string ``("libX.so")``
        # embeds double-quotes, so the dict serializer wraps the whole value in
        # single quotes -> ``libs '("libX.so")';`` which OpenFOAM rejects. Emit it
        # as a real token list (like the typed fvModels do via required_libs) so
        # it renders as an unquoted ``libs ("libX.so");``.
        libs = data.get('libs')
        if isinstance(libs, str):
            s = libs.strip()
            if s.startswith('(') and s.endswith(')'):
                inner = s[1:-1].strip()
                data['libs'] = inner.split() if inner else []
        return data


class WallBoiling(FvModel):
    """v13 ``wallBoiling`` (and ``phaseSurfaceBoiling``) fvModel — the RPI wall-boiling
    model with four nested physics sub-models (partitioning / nucleation-site /
    departure-diameter / departure-frequency). Used by the wallBoiling family
    (wallBoilingIATE/Polydisperse[TwoGroups], boilingBed). The saturationTemperature
    is duplicated from the paired heatTransferLimitedPhaseChange."""

    def __init__(self, *, entry_name='wallBoiling', model_type='wallBoiling',
                 phases='(liquid gas)', phase=None, energySemiImplicit='no',
                 saturation=None, partitioningModel=None, nucleationSiteModel=None,
                 departureDiameterModel=None, departureFrequencyModel=None, enabled=True,
                 optional=None):
        super().__init__(entry_name=entry_name, model_type=model_type,
                         enabled=enabled, required_libs=['"libmultiphaseEulerFvModels.so"'])
        # FA-A78-9: tolerance / useLiquidTemperatureWallFunction / Prt /
        # bubbleWaitingTimeRatio (wallBoiling.C:285-293), written when given.
        self.optional = dict(optional or {})
        self.phases = phases
        self.phase = phase  # phaseSurfaceBoiling names the solid surface phase
        self.energySemiImplicit = energySemiImplicit
        self.saturation = saturation or {}
        self.partitioningModel = partitioningModel or {}
        self.nucleationSiteModel = nucleationSiteModel or {}
        self.departureDiameterModel = departureDiameterModel or {}
        self.departureFrequencyModel = departureFrequencyModel or {}

    def to_openfoam_dict(self) -> dict:
        data = super().to_openfoam_dict()
        if self.phase:
            data['phase'] = self.phase
        data['phases'] = self.phases
        data['energySemiImplicit'] = self.energySemiImplicit
        if self.saturation:
            data['saturationTemperature'] = self.saturation
        for key, sub in (('partitioningModel', self.partitioningModel),
                         ('nucleationSiteModel', self.nucleationSiteModel),
                         ('departureDiameterModel', self.departureDiameterModel),
                         ('departureFrequencyModel', self.departureFrequencyModel)):
            if sub:
                data[key] = sub
        data.update(getattr(self, 'optional', {}))
        return data


class MassDiffusionLimitedPhaseChange(FvModel):
    """v13 ``massDiffusionLimitedPhaseChange`` fvModel (multiphaseEuler multicomponent
    evaporation / dissolution: bubbleColumnEvaporating[Dissolving|Reacting]). Emits a
    nested ``interfaceComposition`` block (one entry per active phase frame — a
    ``saturated`` volatile species and/or a ``Henry`` dissolved species) plus a
    ``diffusiveMassTransfer`` block whose per-frame entries are DERIVED from those
    frames: the dispersed phase's own frame equilibrates instantly (``spherical``),
    the other frame carries the real correlation (``Frossling``).

    interface_compositions: [{frame, type, species:[...], Le, pSat, k:[...]}, ...]
    where the emitted key is ``<p0>_<p1>_inThe_<frame>``.
    """

    def __init__(self, *, entry_name='phaseChange', phases='(gas liquid)',
                 energySemiImplicit='yes', interface_compositions=None,
                 diffusiveBlending='heatAndDiffusiveMassTransfer',
                 diffusiveCorrelation='Frossling', diffusiveLe='1.0', enabled=True):
        super().__init__(entry_name=entry_name, model_type='massDiffusionLimitedPhaseChange',
                         enabled=enabled, required_libs=['"libmultiphaseEulerFvModels.so"'])
        self.phases = phases
        self.energySemiImplicit = energySemiImplicit
        self.interface_compositions = interface_compositions or []
        self.diffusiveBlending = diffusiveBlending
        self.diffusiveCorrelation = diffusiveCorrelation
        self.diffusiveLe = diffusiveLe

    def _phase_pair(self):
        # phases is authored as an OpenFOAM list string, e.g. '(gas liquid)'.
        names = self.phases.strip().lstrip('(').rstrip(')').split()
        return names[0], names[1]

    def to_openfoam_dict(self) -> dict:
        data = super().to_openfoam_dict()
        p0, p1 = self._phase_pair()

        interface = {}
        frames = []
        for comp in self.interface_compositions:
            frame = comp['frame']
            frames.append(frame)
            entry = {'type': comp.get('type', 'saturated')}
            species = comp.get('species') or []
            entry['species'] = '(' + ' '.join(species) + ')'
            if comp.get('type') == 'Henry':
                k = comp.get('k') or []
                entry['k'] = '(' + ' '.join(str(v) for v in k) + ')'
            entry['Le'] = comp.get('Le', self.diffusiveLe)
            if comp.get('type', 'saturated') == 'saturated':
                # A word/number as v13 reads it bare, or a checked sub-dict
                # {type: Antoine|AntoineExtended|constant, ...} (saturation_models).
                from foamflow.base.saturation_models import saturation_pressure_entry
                entry['pSat'] = saturation_pressure_entry(comp.get('pSat', 'ArdenBuck'))
            interface[f'{p0}_{p1}_inThe_{frame}'] = entry

        # diffusiveMassTransfer: for each dispersed direction and each active frame,
        # the dispersed's own frame is spherical (instant), the other Frossling.
        diffusive = {'blending': self.diffusiveBlending}
        for disp, cont in ((p0, p1), (p1, p0)):
            for frame in frames:
                if frame == disp:
                    diffusive[f'{disp}_dispersedIn_{cont}_inThe_{frame}'] = {'type': 'spherical'}
                elif self.diffusiveCorrelation == 'spherical':
                    # GAP-V05-24: sphericalDiffusiveMassTransfer reads no Le
                    # (sphericalDiffusiveMassTransfer.C:47-62)
                    diffusive[f'{disp}_dispersedIn_{cont}_inThe_{frame}'] = {'type': 'spherical'}
                else:
                    diffusive[f'{disp}_dispersedIn_{cont}_inThe_{frame}'] = {
                        'type': self.diffusiveCorrelation, 'Le': self.diffusiveLe}

        data.update({
            'phases': self.phases,
            'energySemiImplicit': self.energySemiImplicit,
            'interfaceComposition': interface,
            'diffusiveMassTransfer': diffusive,
        })
        return data


@dataclass
class IsotropicDamping(FvModel):
    """v13 ``isotropicDamping`` wave model (incompressibleVoF/forcedUpstreamWave)."""
    origin: list = field(default_factory=lambda: [0, 0, 0])
    direction: list = field(default_factory=lambda: [-1, 0, 0])
    scaleStart: str = '0'
    scaleDuration: str = '600'
    lambdaValue: str = '0.5'
    value: list = field(default_factory=lambda: [2, 0, 0])

    def __init__(self, *, entry_name='isotropicDamping', origin=None, direction=None,
                 scaleStart='0', scaleDuration='600', lambdaValue='0.5', value=None, enabled=True,
                 scaleType='halfCosineRamp', U=''):
        super().__init__(entry_name=entry_name, model_type='isotropicDamping', enabled=enabled,
                         required_libs=['"libwaves.so"'])
        # MA-074: forcing.C:92 reads `scale` as any Function1<scalar>; `U` is
        # looked up with default "U" (isotropicDamping.C).
        self.scaleType = scaleType or 'halfCosineRamp'
        self.U = U
        self.origin = origin or [0, 0, 0]
        self.direction = direction or [-1, 0, 0]
        self.scaleStart = scaleStart
        self.scaleDuration = scaleDuration
        self.lambdaValue = lambdaValue
        self.value = value or [2, 0, 0]

    def to_openfoam_dict(self) -> dict:
        data = super().to_openfoam_dict()
        data.update({
            'origin': self.origin,
            'direction': self.direction,
            'scale': {'type': self.scaleType, 'start': self.scaleStart, 'duration': self.scaleDuration},
            'lambda': self.lambdaValue,
            'value': self.value,
        })
        if str(self.U).strip():
            data['U'] = self.U
        return data


@dataclass
class VerticalDamping(FvModel):
    """GAP-V04-12: v13 ``verticalDamping`` wave model
    (src/waves/fvModels/verticalDamping/verticalDamping.C:45-79, forcing/forcing.C:45-103;
    tutorials/incompressibleVoF/forcedUpstreamWave/constant/fvModels.verticalDamping).
    ``lambda`` is required; ``lambdaBoundary`` defaults to 0 and ``writeForceFields``
    to false, so they are written only when set; ``U`` defaults to "U"."""

    def __init__(self, *, entry_name='verticalDamping', origin=None, direction=None,
                 scaleStart='0', scaleDuration='600', lambdaValue='1', lambdaBoundary='',
                 writeForceFields='false', scaleType='halfCosineRamp', U='', enabled=True):
        super().__init__(entry_name=entry_name, model_type='verticalDamping', enabled=enabled,
                         required_libs=['"libwaves.so"'])
        self.origin = origin or [0, 0, 0]
        self.direction = direction or [1, 0, 0]
        self.scaleStart = scaleStart
        self.scaleDuration = scaleDuration
        self.scaleType = scaleType or 'halfCosineRamp'
        self.lambdaValue = lambdaValue
        self.lambdaBoundary = lambdaBoundary
        self.writeForceFields = writeForceFields
        self.U = U

    def to_openfoam_dict(self) -> dict:
        data = super().to_openfoam_dict()
        data.update({
            'origin': self.origin,
            'direction': self.direction,
            'scale': {'type': self.scaleType, 'start': self.scaleStart,
                      'duration': self.scaleDuration},
            'lambda': self.lambdaValue,
        })
        if str(self.lambdaBoundary).strip() not in ('', '0'):
            data['lambdaBoundary'] = self.lambdaBoundary
        if str(self.writeForceFields).strip().lower() in ('true', 'yes', 'on', '1'):
            data['writeForceFields'] = 'true'
        if str(self.U).strip():
            data['U'] = self.U
        return data


@dataclass
class WaveForcing(FvModel):
    """v13 ``waveForcing`` model (incompressibleVoF/floatingObjectWaves)."""
    liquidPhase: str = 'water'
    origins: list = field(default_factory=list)
    directions: list = field(default_factory=list)
    scaleStart: str = '0'
    scaleDuration: str = '0.5'
    lambdaCoeff: str = '5'

    lambdaBoundaryCoeff: str = '0'
    lambdaValue: str = '0.5'
    writeForceFields: str = 'false'
    lambdaSpecification: str = 'lambdaCoeff'

    def __init__(self, *, entry_name='waveForcing', liquidPhase='water', origins=None,
                 directions=None, scaleStart='0', scaleDuration='0.5', lambdaCoeff='5',
                 lambdaBoundaryCoeff='0', lambdaValue='0.5', writeForceFields='false',
                 lambdaSpecification='lambdaCoeff', enabled=True,
                 scaleType='halfCosineRamp', U=''):
        super().__init__(entry_name=entry_name, model_type='waveForcing', enabled=enabled,
                         required_libs=['"libwaves.so"'])
        self.liquidPhase = liquidPhase
        self.scaleType = scaleType or 'halfCosineRamp'   # MA-074
        self.U = U
        self.origins = origins or []
        self.directions = directions or []
        self.scaleStart = scaleStart
        self.scaleDuration = scaleDuration
        self.lambdaCoeff = lambdaCoeff
        self.lambdaBoundaryCoeff = lambdaBoundaryCoeff
        self.lambdaValue = lambdaValue
        self.writeForceFields = writeForceFields
        self.lambdaSpecification = lambdaSpecification

    def to_openfoam_dict(self) -> dict:
        data = super().to_openfoam_dict()
        data['liquidPhase'] = self.liquidPhase
        # forcing.C accepts EITHER one origin/direction or the plural lists; a
        # single-entry list is written in the singular form the tutorials use
        # (incompressibleVoF/forcedUpstreamWave).
        if len(self.origins) == 1 and len(self.directions) == 1:
            data['origin'] = self.origins[0]
            data['direction'] = self.directions[0]
        else:
            data['origins'] = self.origins
            data['directions'] = self.directions
        data['scale'] = {'type': self.scaleType,
                         'start': self.scaleStart, 'duration': self.scaleDuration}
        # waveForcing.C reads lambdaCoeff (and then lambdaBoundaryCoeff);
        # without it the forcing base reads a plain `lambda`. Which of the two
        # is written is an explicit choice, not an inference from a blank field.
        if str(self.lambdaSpecification).strip() == 'lambda':
            data['lambda'] = self.lambdaValue
        else:
            data['lambdaCoeff'] = self.lambdaCoeff
            # forcing.C defaults lambdaBoundary(Coeff) to 0; only a set value
            # is worth writing.
            if str(self.lambdaBoundaryCoeff).strip() not in ('', '0'):
                data['lambdaBoundaryCoeff'] = self.lambdaBoundaryCoeff
        if str(self.writeForceFields).strip().lower() in ('true', 'yes', 'on', '1'):
            data['writeForceFields'] = 'true'
        if str(self.U).strip():
            data['U'] = self.U      # waveForcing.C:112, default "U"
        return data


@dataclass
class InterRegionHeatTransfer(FvModel):
    """v13 ``interRegionHeatTransfer`` (multiRegion/CHT/heatExchanger)."""
    nbrRegion: str = ''
    master: str = 'false'
    interpolationMethod: str = 'intersection'
    semiImplicit: str = 'no'

    def __init__(self, *, entry_name='interRegionHeatTransfer', nbrRegion='', master='false',
                 interpolationMethod='intersection', semiImplicit='no', enabled=True,
                 Av='', AoV='', htcModel='', htc='', htcFunc='', U='', UNbr='',
                 a='', b='', c='', L='', Pr=''):
        super().__init__(entry_name=entry_name, model_type='interRegionHeatTransfer', enabled=enabled,
                         required_libs=['"libinterRegionFvModels.so"'])
        self.nbrRegion = nbrRegion
        self.master = master
        self.interpolationMethod = interpolationMethod
        self.semiImplicit = semiImplicit
        # SMC-001 / SMC-002: the master side also reads the area per unit
        # volume and a heat transfer coefficient model. Blank = not written.
        self.Av = Av
        self.AoV = AoV
        self.htcModel = htcModel
        self.htc = htc
        self.htcFunc = htcFunc
        self.U = U
        self.UNbr = UNbr
        self.a, self.b, self.c, self.L, self.Pr = a, b, c, L, Pr

    @staticmethod
    def _given(value):
        return value is not None and str(value).strip() != ''

    def htc_coeffs(self) -> dict:
        """The ``<model>Coeffs`` body of the selected heatTransferCoefficientModel.

        constant   htc                     constant.C:62
        function1  htcFunc [U]             function1.C:52-66
        function2  htcFunc [U] [UNbr]      function2.C:52-67
        variable   a b c L Pr [U]          variable.C:54-60
        """
        names = {
            'constant': ('htc',),
            'function1': ('htcFunc', 'U'),
            'function2': ('htcFunc', 'U', 'UNbr'),
            'variable': ('a', 'b', 'c', 'L', 'Pr', 'U'),
        }.get(self.htcModel, ())
        return {n: getattr(self, n) for n in names if self._given(getattr(self, n))}

    def to_openfoam_dict(self) -> dict:
        data = super().to_openfoam_dict()
        data.update({
            'nbrRegion': self.nbrRegion,
            'master': self.master,
            'interpolationMethod': self.interpolationMethod,
            'semiImplicit': self.semiImplicit,
        })
        # heatTransferAv.C:50-56: Av wins over AoV.
        if self._given(self.Av):
            data['Av'] = self.Av
        elif self._given(self.AoV):
            data['AoV'] = self.AoV
        if self._given(self.htcModel):
            data['heatTransferCoefficientModel'] = self.htcModel
            coeffs = self.htc_coeffs()
            if coeffs:
                data[f'{self.htcModel}Coeffs'] = coeffs
        return data


@dataclass
class InterRegionPorosityForce(FvModel):
    """v13 ``interRegionPorosityForce`` (multiRegion/CHT/heatExchanger)."""
    nbrRegion: str = ''
    interpolationMethod: str = 'intersection'
    d: list = field(default_factory=lambda: [0, 0, 0])
    f: list = field(default_factory=lambda: [0, 0, 0])
    origin: list = field(default_factory=lambda: [0, 0, 0])
    e1: list = field(default_factory=lambda: [0, 1, 0])
    e2: list = field(default_factory=lambda: [0, 0, 1])

    def __init__(self, *, entry_name='interRegionPorosityForce', nbrRegion='',
                 interpolationMethod='intersection', d=None, f=None, origin=None,
                 e1=None, e2=None, enabled=True, coordinateSystemName=''):
        super().__init__(entry_name=entry_name, model_type='interRegionPorosityForce', enabled=enabled,
                         required_libs=['"libinterRegionFvModels.so"'])
        self.nbrRegion = nbrRegion
        self.coordinateSystemName = coordinateSystemName    # MA-069
        self.interpolationMethod = interpolationMethod
        self.d = d or [0, 0, 0]
        self.f = f or [0, 0, 0]
        self.origin = origin or [0, 0, 0]
        self.e1 = e1 or [0, 1, 0]
        self.e2 = e2 or [0, 0, 1]

    def to_openfoam_dict(self) -> dict:
        data = super().to_openfoam_dict()
        data['interRegionPorosityForceCoeffs'] = {
            'nbrRegion': self.nbrRegion,
            'interpolationMethod': self.interpolationMethod,
            'type': 'DarcyForchheimer',
            'd': self.d,
            'f': self.f,
            # MA-069: a bare word is a lookup into the global coordinateSystems
            # (coordinateSystemNew.C:36-41); blank keeps the inline cartesian block.
            'coordinateSystem': self.coordinateSystemName.strip() or {
                'type': 'cartesian',
                'origin': self.origin,
                'coordinateRotation': {'type': 'axesRotation', 'e1': self.e1, 'e2': self.e2},
            },
        }
        return data


def rotor_disk_table_errors(blade, profiles):
    """Problems that make v13 reject a rotorDisk entry (AUD-108/AUD-120).

    rotorDisk.C:511-512 reads ``blade`` and ``profiles`` as required sub-dicts;
    bladeModel/profileModelList abort on an empty table or a blade row naming
    an unknown profile; lookupProfile.C:111 needs ``data`` and
    seriesProfile.C:96-97 needs ``CdCoeffs`` / ``ClCoeffs``. Nothing is invented:
    the caller refuses the save."""
    errors = []
    blade = blade or []
    profiles = profiles or {}
    if not blade:
        errors.append('The blade table is empty (add at least one blade row).')
    if not profiles:
        errors.append('The profiles table is empty (add at least one profile).')
    for row in blade:
        name = row[0] if row else ''
        if profiles and name not in profiles:
            errors.append(f'Blade row names the profile "{name}", which is not in the profiles table.')
    for name, spec in profiles.items():
        kind = (spec or {}).get('type', 'lookup') or 'lookup'
        if kind == 'series':
            for key in ('CdCoeffs', 'ClCoeffs'):
                if not spec.get(key):
                    errors.append(f'Series profile "{name}" needs {key}.')
        elif kind == 'lookup':
            if not spec.get('data'):
                errors.append(f'Lookup profile "{name}" needs at least one "angle Cd Cl" row.')
        else:
            errors.append(f'Profile "{name}" has unsupported type "{kind}" (lookup or series).')
    return errors


@dataclass
class RotorDisk(FvModel):
    """v13 ``rotorDisk`` model (incompressibleFluid/rotorDisk).

    Distinct from the simple actuationDisk. ``blade`` and ``profiles`` are
    pass-through nested structures (the blade/profile-table editor is a GUI-phase
    follow-up); they default to empty and are emitted as given.
    """
    cellZone: str = 'rotatingZone'
    nBlades: str = '3'
    tipEffect: str = '0.96'
    inletFlowType: str = 'local'
    inletVelocity: list = field(default_factory=lambda: [0, 1, 0])
    origin: list = field(default_factory=lambda: [0, 0, 0])
    axis: list = field(default_factory=lambda: [0, 1, 0])
    refDirection: list = field(default_factory=lambda: [0, 0, 1])
    omega: str = '1000 [rpm]'
    trimModel: str = 'fixedTrim'
    theta0: str = '0'
    theta1c: str = '0'
    theta1s: str = '0'
    beta0: str = '0'
    beta1c: str = '0'
    beta2s: str = '0'
    rhoRef: str = ''
    blade: dict = field(default_factory=dict)
    profiles: dict = field(default_factory=dict)
    geometryMode: str = 'specified'
    pointAbove: list = field(default_factory=list)
    targetTrim: dict = field(default_factory=dict)

    def __init__(self, *, entry_name='rotorDisk', cellZone='rotatingZone', nBlades='3',
                 tipEffect='0.96', inletFlowType='local', inletVelocity=None, origin=None,
                 axis=None, refDirection=None, omega='1000 [rpm]', trimModel='fixedTrim',
                 theta0='0', theta1c='0', theta1s='0',
                 beta0='0', beta1c='0', beta2s='0',
                 rhoRef='', blade=None, profiles=None, enabled=True,
                 geometryMode='specified', pointAbove=None, targetTrim=None,
                 inletNormalVelocity='', UName=''):
        super().__init__(entry_name=entry_name, model_type='rotorDisk', enabled=enabled,
                         required_libs=['"librotorDisk.so"'])
        # SMC-026: rotorDisk.C:296-381 geometryMode auto|specified; the
        # targetCoeffTrim body is the trim model's own sub-dictionary.
        self.geometryMode = geometryMode or 'specified'
        self.inletNormalVelocity = inletNormalVelocity
        self.UName = UName
        self.pointAbove = pointAbove or []
        self.targetTrim = targetTrim or {}
        self.cellZone = cellZone
        self.nBlades = nBlades
        self.tipEffect = tipEffect
        self.inletFlowType = inletFlowType
        self.inletVelocity = inletVelocity or [0, 1, 0]
        self.origin = origin or [0, 0, 0]
        self.axis = axis or [0, 1, 0]
        self.refDirection = refDirection or [0, 0, 1]
        self.omega = omega
        self.trimModel = trimModel
        self.theta0 = theta0
        self.theta1c = theta1c
        self.theta1s = theta1s
        self.beta0 = beta0
        self.beta1c = beta1c
        self.beta2s = beta2s
        self.rhoRef = rhoRef
        self.blade = blade or {}
        self.profiles = profiles or {}

    def to_openfoam_dict(self) -> dict:
        data = super().to_openfoam_dict()
        if self.trimModel == 'targetCoeffTrim' and self.targetTrim:
            # targetCoeffTrim.C:228-250: target{}, pitchAngles{}, calcFrequency,
            # alpha (+ optional nIter/tol/relax/dTheta) -- the model's own body.
            trim_coeffs = dict(self.targetTrim)
        else:
            # v13 fixedTrim::read() looks theta0/theta1c/theta1s up
            # unconditionally (in degrees) from the <trimModel>Coeffs sub-dict,
            # so the block must always be present for fixedTrim.
            trim_coeffs = {
                'theta0': self.theta0,
                'theta1c': self.theta1c,
                'theta1s': self.theta1s,
            }
        data.update({
            'cellZone': self.cellZone,
            'nBlades': self.nBlades,
            'tipEffect': self.tipEffect,
            'inletFlowType': self.inletFlowType,
            **({'inletNormalVelocity': self.inletNormalVelocity}
               if self.inletFlowType == 'surfaceNormal' and str(self.inletNormalVelocity).strip()
               else {'inletVelocity': self.inletVelocity}),   # MA-072: rotorDisk.C:130-137
            'geometryMode': 'auto' if self.geometryMode == 'auto' else 'specified',
        })
        if str(self.UName).strip():
            data['U'] = self.UName    # rotorDisk.C:76, default "U"
        if self.geometryMode == 'auto':
            # rotorDisk.C:300-365: the origin and axis are derived from the
            # cell zone; pointAbove only fixes the axis sense.
            if self.pointAbove:
                data['pointAbove'] = self.pointAbove
        else:
            data['origin'] = self.origin
            data['axis'] = self.axis
        data.update({
            'refDirection': self.refDirection,
            'omega': self.omega,
            'trimModel': self.trimModel,
            f'{self.trimModel}Coeffs': trim_coeffs,
            # v13 rotorDisk::read does dict.subDict("flapCoeffs") — a REQUIRED
            # sub-dict (not optionalSubDict), all three angles in degrees.
            'flapCoeffs': {
                'beta0': self.beta0,
                'beta1c': self.beta1c,
                'beta2s': self.beta2s,
            },
            **_rhoRefEntry(self.rhoRef),   # AUD-141 (rhoRef only); DF-19: written only when filled
        })
        # blade/profiles are emitted only when populated (the table editor is a
        # GUI-phase follow-up); empty blocks would be invalid v13 dictionaries.
        if self.blade:
            data['blade'] = self.blade
        if self.profiles:
            data['profiles'] = self.profiles
        return data


class BXiIgnited(FvModel):
    def __init__(self, *, enabled=True):
        super().__init__('ignition', 'bXiIgnited', enabled)


@dataclass
class ConstantBXiIgnition(FvModel):
    cellZone: str = 'ignition'
    start: str = '-15'
    duration: str = '20'
    strength: str = '2'
    xiCorrType: str = 'spherical'
    xiCorrCellZone: str = 'all'

    def __init__(self, *, cellZone='ignition', start='-15', duration='20', strength='2',
                 xiCorrType='spherical', xiCorrCellZone='all',
                 xiCorrThickness='0.001', xiCorrCylinderFraction='0.25',
                 xiCorrBMin='', xiCorrSphereFraction='', enabled=True):
        super().__init__('ignition', 'constantbXiIgnition', enabled)
        self.cellZone = cellZone
        self.start = start
        self.duration = duration
        self.strength = strength
        self.xiCorrType = xiCorrType
        self.xiCorrCellZone = xiCorrCellZone
        self.xiCorrThickness = xiCorrThickness
        self.xiCorrCylinderFraction = xiCorrCylinderFraction
        # MA-054: optional XiCorr keys, written only when set (v13 defaults apply)
        self.xiCorrBMin = xiCorrBMin
        self.xiCorrSphereFraction = xiCorrSphereFraction

    def to_openfoam_dict(self) -> dict:
        data = super().to_openfoam_dict()
        xiCorr = {
            'type': self.xiCorrType,
            'cellZone': self.xiCorrCellZone,
        }
        # A cylindrical XiCorr needs its geometry (thickness + cylinderFraction);
        # spherical takes none. Emitting them for spherical would be harmless but
        # noisy, so gate on type.
        if self.xiCorrType == 'cylindrical':
            xiCorr['thickness'] = self.xiCorrThickness
            xiCorr['cylinderFraction'] = self.xiCorrCylinderFraction
        elif self.xiCorrType == 'spherical' and str(self.xiCorrSphereFraction).strip():
            xiCorr['sphereFraction'] = self.xiCorrSphereFraction
        if str(self.xiCorrBMin).strip():
            xiCorr['bMin'] = self.xiCorrBMin
        data.update({
            'cellZone': self.cellZone,
            'start': self.start,
            'duration': self.duration,
            'strength': self.strength,
            'XiCorr': xiCorr,
        })
        return data


class MultiCycleConstantBXiIgnition(ConstantBXiIgnition):
    """Repeating (multi-cycle) constant-b Xi ignition for a running engine.

    Adds a per-cycle ``period`` and a ``combustionDuration`` on top of the
    single constantBXiIgnition (start/duration/strength/XiCorr). Used by
    engine tutorials that run many crank-angle cycles (e.g. engine2Valve2D)."""

    def __init__(self, *, period='720', combustionDuration='245', **kwargs):
        super().__init__(**kwargs)
        self.model_type = 'multiCycleConstantbXiIgnition'
        self.period = period
        self.combustionDuration = combustionDuration

    def to_openfoam_dict(self) -> dict:
        data = super().to_openfoam_dict()
        # Insert the cyclic parameters (order mirrors the reference dictionary:
        # period + combustionDuration alongside start/duration/strength).
        data['period'] = self.period
        data['combustionDuration'] = self.combustionDuration
        return data


class V13RegistryFvModel(FvModel):
    """An fvModel from ``v13_registry.SPECS`` authored as a structured entry.

    Covers the v13 models without a dedicated dialog (R2-fix5 GFVM, SMC-xxx).
    The entry's own keys are emitted in the order given; ``libs`` default to the
    spec's tutorial libraries unless the entry names its own. Code blocks
    (``coded``) are carried as ``#{ ... #}`` code streams.
    """

    def __init__(self, *, kind, entry_name=None, params=None, enabled=True):
        from .v13_registry import SPECS
        spec = SPECS[kind]
        super().__init__(entry_name=entry_name or kind, model_type=spec['type'],
                         enabled=enabled, required_libs=list(spec['libs']))
        self.kind = kind
        self._spec = spec
        self.params = dict(params or {})

    def to_openfoam_dict(self) -> dict:
        data = super().to_openfoam_dict()
        code_keys = self._spec['code']
        for key, value in self.params.items():
            if key in ('type', 'kind', 'name', 'region', 'enabled'):
                continue
            if key == 'libs':
                libs = value if isinstance(value, list) else [value]
                data['libs'] = [x if str(x).startswith('"') else f'"{x}"' for x in libs]
            elif key in code_keys:
                from PyFoam.Basics.DataStructures import Codestream
                data[key] = Codestream(str(value))
            else:
                data[key] = value
        return data


def target_coeff_trim_coeffs(values) -> dict:
    """GAP-V04-69..82: the targetCoeffTrimCoeffs body from the structured Rotor Disk
    fields (src/fvModels/rotorDisk/trimModel/targetCoeff/targetCoeffTrim.C:223-250).

    ``target`` holds thrust/pitch/roll, named with the ``Coeff`` suffix while
    useCoeffs is true (the v13 default, :228-237); ``pitchAngles`` holds
    theta0Ini/theta1cIni/theta1sIni in degrees (:239-242); calcFrequency (:244) and
    alpha (:250) are required; nIter, tol, relax, dTheta (:246-248) keep their v13
    defaults (50, 1e-8, 1, 0.1 deg, :205-208) when blank. ``{}`` when nothing is set."""
    values = {k: str(v).strip() for k, v in (values or {}).items() if str(v).strip()}
    if not values:
        return {}
    use_coeffs = values.get('useCoeffs', 'true').lower() not in ('false', 'no', 'off', '0')
    ext = 'Coeff' if use_coeffs else ''
    target = {} if use_coeffs else {'useCoeffs': 'false'}
    for key in ('thrust', 'pitch', 'roll'):
        target[key + ext] = values.get(key, '0')
    data = {
        'target': target,
        'pitchAngles': {key: values.get(key, '0')
                        for key in ('theta0Ini', 'theta1cIni', 'theta1sIni')},
        'calcFrequency': values.get('calcFrequency', '1'),
    }
    for key in ('nIter', 'tol', 'relax', 'dTheta'):
        if key in values:
            data[key] = values[key]
    data['alpha'] = values.get('alpha', '1')
    return data


# GW.6 lane A, DF-19 (owner yes 2026-12-07), appended so no cited line moves. v13 rotorDisk reads rhoRef only if
# present (src/fvModels/rotorDisk/rotorDisk.C:107-111; rhoRef_(-1) at :513) and stops only in the incompressible
# addSup(U, eqn) when it is missing (:556-560); a compressible run uses the solver's rho (:577-612). FoamFlow wrote an
# invented 1000 (water) for every case. Blank now means "not written"; the incompressibleFluid case that needs it is
# refused at Save (commands/cell_zones/rotor_disk.py) and here, with what to enter.
def _rhoRefEntry(rhoRef) -> dict:
    text = '' if rhoRef is None else str(rhoRef).strip()
    if text:
        return {'rhoRef': text}
    if rotorDiskNeedsRhoRef():
        raise ValueError(RHO_REF_REQUIRED)
    return {}


RHO_REF_REQUIRED = ('Rotor Disk: rhoRef is empty, and this incompressible case needs it: OpenFOAM v13 rotorDisk stops '
                    'with "rhoRef not set, required for incompressible flow" (rotorDisk.C:556-560). Enter the fluid '
                    'density in kg/m3 (for example 1.225 for air, 1000 for water) in Cell Zone Conditions > Rotor Disk.')


def rotorDiskNeedsRhoRef() -> bool:
    """True when the case's solver module is incompressibleFluid: the only v13 module whose momentum equation calls
    rotorDisk's incompressible addSup (applications/modules/incompressibleFluid/momentumPredictor.C:42)."""
    try:
        from foamflow.openfoam import solver as _solver
        return _solver.findSolver().solver_module == 'incompressibleFluid'
    except Exception:  # noqa: BLE001 - no solver resolvable: nothing to refuse on
        return False
