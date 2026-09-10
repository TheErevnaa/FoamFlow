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
                 model='Kunz', pSat='2300', kunz=None, enabled=True):
        super().__init__(entry_name=entry_name, model_type='multiphaseEuler::cavitation',
                         enabled=enabled,
                         required_libs=['"libmultiphaseEulerFvModels.so"'])
        self.phases = phases
        self.model = model
        self.pSat = pSat
        self.kunz = kunz or {}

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
        return data


@dataclass
class VoFTurbulenceDamping(FvModel):
    delta: str = '1e-4'

    def __init__(self, *, delta='1e-4', enabled=True):
        super().__init__('turbulenceDamping', 'compressible::VoFTurbulenceDamping', enabled)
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
    cellZone: str = 'volumeSource'
    volumetricFlowRate: str = '0'

    def __init__(self, *, cellZone='volumeSource', volumetricFlowRate='0', enabled=True):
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
    saturationTemperature sub-dict (constant, or Antoine/function1 forms)."""
    phases: str = '(steam water)'
    energySemiImplicit: str = 'yes'
    pressureImplicit: str = 'no'
    saturationType: str = 'constant'
    saturationValue: str = '372.76'

    def __init__(self, *, entry_name='phaseChange', phases='(steam water)',
                 energySemiImplicit='yes', pressureImplicit='no',
                 saturationType='constant', saturationValue='372.76',
                 saturation=None, model_type='heatTransferLimitedPhaseChange', enabled=True):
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

    def _saturation_dict(self):
        if self.saturation:
            return self.saturation
        return {'type': self.saturationType, 'value': self.saturationValue}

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
                 departureDiameterModel=None, departureFrequencyModel=None, enabled=True):
        super().__init__(entry_name=entry_name, model_type=model_type,
                         enabled=enabled, required_libs=['"libmultiphaseEulerFvModels.so"'])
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
                entry['pSat'] = comp.get('pSat', 'ArdenBuck')
            interface[f'{p0}_{p1}_inThe_{frame}'] = entry

        # diffusiveMassTransfer: for each dispersed direction and each active frame,
        # the dispersed's own frame is spherical (instant), the other Frossling.
        diffusive = {'blending': self.diffusiveBlending}
        for disp, cont in ((p0, p1), (p1, p0)):
            for frame in frames:
                if frame == disp:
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
                 scaleStart='0', scaleDuration='600', lambdaValue='0.5', value=None, enabled=True):
        super().__init__(entry_name=entry_name, model_type='isotropicDamping', enabled=enabled,
                         required_libs=['"libwaves.so"'])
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
            'scale': {'type': 'halfCosineRamp', 'start': self.scaleStart, 'duration': self.scaleDuration},
            'lambda': self.lambdaValue,
            'value': self.value,
        })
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
                 lambdaSpecification='lambdaCoeff', enabled=True):
        super().__init__(entry_name=entry_name, model_type='waveForcing', enabled=enabled,
                         required_libs=['"libwaves.so"'])
        self.liquidPhase = liquidPhase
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
        data['scale'] = {'type': 'halfCosineRamp',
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
        return data


@dataclass
class InterRegionHeatTransfer(FvModel):
    """v13 ``interRegionHeatTransfer`` (multiRegion/CHT/heatExchanger)."""
    nbrRegion: str = ''
    master: str = 'false'
    interpolationMethod: str = 'intersection'
    semiImplicit: str = 'no'

    def __init__(self, *, entry_name='interRegionHeatTransfer', nbrRegion='', master='false',
                 interpolationMethod='intersection', semiImplicit='no', enabled=True):
        super().__init__(entry_name=entry_name, model_type='interRegionHeatTransfer', enabled=enabled,
                         required_libs=['"libinterRegionFvModels.so"'])
        self.nbrRegion = nbrRegion
        self.master = master
        self.interpolationMethod = interpolationMethod
        self.semiImplicit = semiImplicit

    def to_openfoam_dict(self) -> dict:
        data = super().to_openfoam_dict()
        data.update({
            'nbrRegion': self.nbrRegion,
            'master': self.master,
            'interpolationMethod': self.interpolationMethod,
            'semiImplicit': self.semiImplicit,
        })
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
                 e1=None, e2=None, enabled=True):
        super().__init__(entry_name=entry_name, model_type='interRegionPorosityForce', enabled=enabled,
                         required_libs=['"libinterRegionFvModels.so"'])
        self.nbrRegion = nbrRegion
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
            'coordinateSystem': {
                'type': 'cartesian',
                'origin': self.origin,
                'coordinateRotation': {'type': 'axesRotation', 'e1': self.e1, 'e2': self.e2},
            },
        }
        return data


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
    rhoRef: str = '1000'
    rhoInf: str = '1'
    blade: dict = field(default_factory=dict)
    profiles: dict = field(default_factory=dict)

    def __init__(self, *, entry_name='rotorDisk', cellZone='rotatingZone', nBlades='3',
                 tipEffect='0.96', inletFlowType='local', inletVelocity=None, origin=None,
                 axis=None, refDirection=None, omega='1000 [rpm]', trimModel='fixedTrim',
                 theta0='0', theta1c='0', theta1s='0',
                 beta0='0', beta1c='0', beta2s='0',
                 rhoRef='1000', rhoInf='1', blade=None, profiles=None, enabled=True):
        super().__init__(entry_name=entry_name, model_type='rotorDisk', enabled=enabled,
                         required_libs=['"librotorDisk.so"'])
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
        self.rhoInf = rhoInf
        self.blade = blade or {}
        self.profiles = profiles or {}

    def to_openfoam_dict(self) -> dict:
        data = super().to_openfoam_dict()
        data.update({
            'cellZone': self.cellZone,
            'nBlades': self.nBlades,
            'tipEffect': self.tipEffect,
            'inletFlowType': self.inletFlowType,
            'inletVelocity': self.inletVelocity,
            'geometryMode': 'specified',
            'origin': self.origin,
            'axis': self.axis,
            'refDirection': self.refDirection,
            'omega': self.omega,
            'trimModel': self.trimModel,
            # v13 fixedTrim::read() looks theta0/theta1c/theta1s up
            # unconditionally (in degrees) from the <trimModel>Coeffs sub-dict,
            # so the block must always be present for fixedTrim.
            f'{self.trimModel}Coeffs': {
                'theta0': self.theta0,
                'theta1c': self.theta1c,
                'theta1s': self.theta1s,
            },
            # v13 rotorDisk::read does dict.subDict("flapCoeffs") — a REQUIRED
            # sub-dict (not optionalSubDict), all three angles in degrees.
            'flapCoeffs': {
                'beta0': self.beta0,
                'beta1c': self.beta1c,
                'beta2s': self.beta2s,
            },
            'rhoRef': self.rhoRef,
            'rhoInf': self.rhoInf,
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
                 xiCorrThickness='0.001', xiCorrCylinderFraction='0.25', enabled=True):
        super().__init__('ignition', 'constantbXiIgnition', enabled)
        self.cellZone = cellZone
        self.start = start
        self.duration = duration
        self.strength = strength
        self.xiCorrType = xiCorrType
        self.xiCorrCellZone = xiCorrCellZone
        self.xiCorrThickness = xiCorrThickness
        self.xiCorrCylinderFraction = xiCorrCylinderFraction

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
