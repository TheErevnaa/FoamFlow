# -*- coding: utf-8 -*-
"""The field definitions of the fvModels groups (models.fvmodels).

Plain data shared by the fvModels editors of the Models dialogs and by the
``models.fvmodels.save`` command: which leaves a group has, their kind
(text, bool, bool_yes, vector, combo), the choices of a combo, the default a
new group starts with, and whether a blank numeric leaf is left out.
The labels are the captions the editors show.
"""
from __future__ import annotations

from dataclasses import dataclass

@dataclass(frozen=True)
class FieldSpec:
    key: str
    label: str
    default: object = ''
    kind: str = 'text'              # text | bool | bool_yes | vector | combo
    choices: tuple[tuple[str, str], ...] = ()
    object_name: str = ''
    # Shown when the model was never configured (its element is absent); the
    # plain `default` applies to a configured model missing this child.
    new_default: object = None
    # A numeric leaf that is minOccurs=0 in the schema: blank means "not written",
    # and an empty string is not a valid xs:double, so blank removes/never creates it.
    omit_blank: bool = False


def editor_specs():
    """Field definitions shared by destination dialogs and parity tests."""
    return {
        'vof_turbulence': (
            FieldSpec('delta', 'Damping Delta', '1e-4', object_name='vofTurbulenceDampingDelta'),),
        'phase_limit': (
            FieldSpec('field', 'Stabilisation Field', 'sigma.liquid', object_name='phaseLimitField'),
            FieldSpec('rate', 'Stabilisation Rate', 'rLambda.liquid', object_name='phaseLimitRate'),
            FieldSpec('residualAlpha', 'Residual Alpha', '5e-3', object_name='phaseLimitResidualAlpha'),
        ),
        'phase_turbulence': (
            FieldSpec('alphaInversion', 'Alpha Inversion', '0.1', object_name='ptsAlphaInversion'),
            # GG-585: blank = every moving phase. FA-A02-11: a new model starts
            # blank; 'gas' (the hydrofoil name) matched no phase in most cases.
            FieldSpec('phases', 'Phases (blank = all moving)', '', object_name='ptsPhases'),),
        'phase_change': (
            FieldSpec('mechanism', 'Mechanism', 'heatTransferLimitedPhaseChange', 'combo', (
                ('Heat-transfer limited', 'heatTransferLimitedPhaseChange'),
                ('Mass-diffusion limited', 'massDiffusionLimitedPhaseChange'),
                # GAP-V04-5 coefficientPhaseChange.C:43-48, GAP-V04-4 coefficientMassTransfer.C:43-46
                ('Coefficient phase change', 'coefficientPhaseChange'),
                ('Coefficient mass transfer', 'coefficientMassTransfer')),
                'pcMechanism'),
            FieldSpec('phases', 'Phases', '', object_name='pcPhases'),
            FieldSpec('saturationTemperature/type', 'Saturation Type', 'constant', 'combo', (('Constant', 'constant'), ('Antoine', 'Antoine'), ('Polynomial', 'polynomial'), ('Function1 table Tsat(p)', 'function1')), 'pcSatType'),
            FieldSpec('saturationTemperature/value', 'Saturation Value', '372.76', object_name='pcSatValue'), FieldSpec('saturationTemperature/A', 'Antoine A [-]', '', object_name='pcSatA', omit_blank=True), FieldSpec('saturationTemperature/B', 'Antoine B [K]', '', object_name='pcSatB', omit_blank=True), FieldSpec('saturationTemperature/C', 'Antoine C [K]', '', object_name='pcSatC', omit_blank=True), FieldSpec('saturationTemperature/coefficients', 'Polynomial C0 .. C7', '', object_name='pcSatCoefficients', omit_blank=True),
            # GAP-V05-45: function1 Tsat(p) as an inline table (function1Temperature.C:54-56)
            FieldSpec('saturationTemperature/values', 'Tsat(p) table: (p [Pa] Tsat [K]) rows', '', object_name='pcSatValues', omit_blank=True),
            FieldSpec('energySemiImplicit', 'Energy semi-implicit', True, 'bool', object_name='pcEnergySemiImplicit'),
            FieldSpec('pressureImplicit', 'Pressure implicit', False, 'bool', object_name='pcPressureImplicit'),
            FieldSpec('interfaceComposition', 'Interface Composition (YAML)', '', object_name='pcInterfaceComposition'),
            FieldSpec('diffusiveBlending', 'Diffusive Blending', 'heatAndDiffusiveMassTransfer', object_name='pcDiffusiveBlending'),
            # GAP-V05-23/24: the v13 diffusiveMassTransferModels (Frossling.H:69 reads Le;
            # sphericalDiffusiveMassTransfer.H:65 reads nothing)
            FieldSpec('diffusiveCorrelation', 'Diffusive Correlation', 'Frossling', 'combo', (
                ('Frossling (uses Le)', 'Frossling'), ('spherical', 'spherical')),
                'pcDiffusiveCorrelation'),
            FieldSpec('diffusiveLe', 'Diffusive Le', '1.0', object_name='pcDiffusiveLe'),
            FieldSpec('C', 'Transfer Coefficient C [kg/m^2/s] (coefficient mechanisms)', '0.1',
                      object_name='pcCoefficientC'),
        ),
        # GAP-V05-10/12..22: wallBoiling / phaseSurfaceBoiling with their four
        # sub-models (wallBoiling.C:242-293; phaseSurfaceBoiling.C:59-94,261).
        # Defaults follow tutorials/multiRegion/CHT/wallBoiling fluid/fvModels.
        'wall_boiling': (
            FieldSpec('model', 'Model', 'wallBoiling', 'combo', (
                ('Wall boiling (wall patches)', 'wallBoiling'),
                ('Phase surface boiling (on a solid phase)', 'phaseSurfaceBoiling')),
                'wbModel'),
            FieldSpec('phase', 'Solid Phase (surface boiling)', '', object_name='wbPhase', omit_blank=True),
            FieldSpec('phases', 'Phases (liquid vapour)', '(liquid gas)', object_name='wbPhases'),
            FieldSpec('energySemiImplicit', 'Energy semi-implicit', False, 'bool_yes', object_name='wbEnergySemiImplicit'),
            FieldSpec('saturationTemperature/type', 'Saturation Type', 'constant', 'combo', (('Constant', 'constant'), ('Antoine', 'Antoine'), ('Polynomial', 'polynomial'), ('Function1 table Tsat(p)', 'function1')), 'wbSatType'),
            FieldSpec('saturationTemperature/value', 'Saturation Value [K]', '372.76', object_name='wbSatValue'),
            FieldSpec('saturationTemperature/A', 'Antoine A [-]', '', object_name='wbSatA', omit_blank=True),
            FieldSpec('saturationTemperature/B', 'Antoine B [K]', '', object_name='wbSatB', omit_blank=True),
            FieldSpec('saturationTemperature/C', 'Antoine C [K]', '', object_name='wbSatC', omit_blank=True),
            FieldSpec('saturationTemperature/coefficients', 'Polynomial C0 .. C7', '', object_name='wbSatCoefficients', omit_blank=True),
            FieldSpec('saturationTemperature/values', 'Tsat(p) table: (p [Pa] Tsat [K]) rows', '', object_name='wbSatValues', omit_blank=True),
            FieldSpec('partitioningModel', 'Partitioning Model', 'Lavieville', 'combo', (
                ('Lavieville', 'Lavieville'), ('cosine', 'cosine'), ('linear', 'linear'),
                ('phaseFraction', 'phaseFraction')), 'wbPartitioning'),
            FieldSpec('alphaCrit', 'alphaCrit [-]', '0.2', object_name='wbAlphaCrit', omit_blank=True),
            FieldSpec('alphaLiquid0', 'alphaLiquid0 [-]', '', object_name='wbAlphaLiquid0', omit_blank=True),
            FieldSpec('alphaLiquid1', 'alphaLiquid1 [-]', '', object_name='wbAlphaLiquid1', omit_blank=True),
            FieldSpec('nucleationSiteModel', 'Nucleation Site Model', 'LemmertChawla', 'combo', (
                ('LemmertChawla', 'LemmertChawla'),
                ('KocamustafaogullariIshii', 'KocamustafaogullariIshii')), 'wbNucleation'),
            FieldSpec('Cn', 'Cn [-] (blank = 1)', '', object_name='wbCn', omit_blank=True),
            FieldSpec('NRef', 'NRef [1/m2] (blank = 9.922e5)', '', object_name='wbNRef', omit_blank=True),
            FieldSpec('deltaTRef', 'deltaTRef [K] (blank = 10)', '', object_name='wbDeltaTRef', omit_blank=True),
            FieldSpec('departureDiameterModel', 'Departure Diameter Model', 'TolubinskiKostanchuk', 'combo', (
                ('TolubinskiKostanchuk', 'TolubinskiKostanchuk'),
                ('KocamustafaogullariIshii', 'KocamustafaogullariIshii')), 'wbDepartureDiameter'),
            FieldSpec('dRef', 'dRef [m] (blank = 6e-4)', '', object_name='wbDRef', omit_blank=True),
            FieldSpec('dMax', 'dMax [m] (blank = 0.0014)', '', object_name='wbDMax', omit_blank=True),
            FieldSpec('dMin', 'dMin [m] (blank = 1e-6)', '', object_name='wbDMin', omit_blank=True),
            FieldSpec('phi', 'Contact angle phi [deg]', '', object_name='wbPhi', omit_blank=True),
            FieldSpec('departureFrequencyModel', 'Departure Frequency Model', 'KocamustafaogullariIshii', 'combo', (
                ('KocamustafaogullariIshii', 'KocamustafaogullariIshii'), ('Cole', 'Cole')),
                'wbDepartureFrequency'),
            FieldSpec('Cf', 'Cf [-] (blank = 1.18)', '', object_name='wbCf', omit_blank=True),
            FieldSpec('tolerance', 'Tolerance (blank = rootSmall)', '', object_name='wbTolerance', omit_blank=True),
            FieldSpec('useLiquidTemperatureWallFunction', 'Liquid temperature wall function', '', 'combo', (
                ('(not written: yes)', ''), ('yes', 'yes'), ('no', 'no')), 'wbLiquidTWallFunction'),
            FieldSpec('Prt', 'Prt [-] (blank = 0.85)', '', object_name='wbPrt', omit_blank=True),
            FieldSpec('bubbleWaitingTimeRatio', 'Bubble waiting time ratio (blank = 0.8)', '', object_name='wbBubbleWaitingTimeRatio', omit_blank=True),
        ),
        # GAP-V05-5/7/8/9/11: multiphaseEuler fvModels (reactionDrivenPhaseChange.C:49-52,
        # phaseChange.C:45,101-122; homogeneousCondensation.C:46-53;
        # homogeneousLiquidPhaseSeparation.C:52-70; KochFriedlanderSintering.C:54-65,87-91;
        # interfaceTurbulenceDamping.C:188-200). Defaults follow titaniaSynthesis/constant/fvModels
        # and the Usage examples of homogeneousCondensation.H, homogeneousLiquidPhaseSeparation.H,
        # interfaceTurbulenceDamping.H.
        'reaction_driven_phase_change': (
            FieldSpec('phases', 'Phases (from to)', '(vapour particles)', object_name='rdpcPhases', omit_blank=True),
            FieldSpec('species', 'Species (space separated)', 'TiO2', object_name='rdpcSpecies', omit_blank=True),
            FieldSpec('energySemiImplicit', 'Energy semi-implicit', False, 'bool_yes', object_name='rdpcEnergySemiImplicit'),
        ),
        'homogeneous_condensation': (
            FieldSpec('phases', 'Phases (from to)', '(gas water)', object_name='hcPhases', omit_blank=True),
            FieldSpec('specie', 'Condensing specie', 'H2O', object_name='hcSpecie', omit_blank=True),
            FieldSpec('energySemiImplicit', 'Energy semi-implicit', False, 'bool_yes', object_name='hcEnergySemiImplicit'),
            FieldSpec('pSatType', 'Saturation pressure model', 'ArdenBuck', 'combo', (
                ('ArdenBuck', 'ArdenBuck'), ('constant', 'constant'), ('Antoine', 'Antoine')), 'hcPSatType'),
            FieldSpec('pSatValue', 'pSat [Pa]', '', object_name='hcPSatValue', omit_blank=True),
            FieldSpec('A', 'Antoine A [-]', '', object_name='hcPSatA', omit_blank=True),
            FieldSpec('B', 'Antoine B [K]', '', object_name='hcPSatB', omit_blank=True),
            FieldSpec('C', 'Antoine C [K]', '', object_name='hcPSatC', omit_blank=True),
        ),
        'homogeneous_liquid_phase_separation': (
            FieldSpec('phases', 'Phases (from to)', '(liquid sugar)', object_name='hlpsPhases', omit_blank=True),
            FieldSpec('specie', 'Separating specie', 'C6H12O6', object_name='hlpsSpecie', omit_blank=True),
            FieldSpec('energySemiImplicit', 'Energy semi-implicit', False, 'bool_yes', object_name='hlpsEnergySemiImplicit'),
            FieldSpec('solubilityType', 'Solubility Y(T)', 'constant', 'combo', (
                ('constant', 'constant'), ('table Y(T)', 'table')), 'hlpsSolubilityType'),
            FieldSpec('solubilityValue', 'Solubility [-]', '0.9', object_name='hlpsSolubilityValue', omit_blank=True),
            FieldSpec('solubilityValues', 'Solubility table: (T [K] Y [-]) rows', '', object_name='hlpsSolubilityValues', omit_blank=True),
        ),
        'koch_friedlander_sintering': (
            FieldSpec('populationBalance', 'Population balance', 'aggregates', object_name='kfsPopulationBalance', omit_blank=True),
            FieldSpec('Cs', 'Cs [m^-n K^-m s]', '8.3e24', object_name='kfsCs', omit_blank=True),
            FieldSpec('n', 'Diameter exponent n [-]', '4.0', object_name='kfsN', omit_blank=True),
            FieldSpec('m', 'Temperature exponent m [-]', '1.0', object_name='kfsM', omit_blank=True),
            FieldSpec('Ta', 'Activation temperature Ta [K]', '3700.0', object_name='kfsTa', omit_blank=True),
            FieldSpec('dpMin', 'Minimum primary diameter dpMin [m] (blank = 0)', '', object_name='kfsDpMin', omit_blank=True),
        ),
        'interface_turbulence_damping': (
            FieldSpec('phase', 'Phase', 'water', object_name='itdPhase', omit_blank=True),
            FieldSpec('delta', 'Interface thickness delta [m]', '1e-4', object_name='itdDelta', omit_blank=True),
            FieldSpec('C2', 'C2 [-] (blank = 1.92)', '', object_name='itdC2', omit_blank=True),
            FieldSpec('betaStar', 'betaStar [-] (blank = 0.09)', '', object_name='itdBetaStar', omit_blank=True),
            FieldSpec('beta', 'beta [-] (blank = 0.072)', '', object_name='itdBeta', omit_blank=True),
        ),
        'isotropic_damping': (
            FieldSpec('origin', 'Origin', (0, 0, 0), 'vector', object_name='isoOrigin'),
            FieldSpec('direction', 'Direction', (-1, 0, 0), 'vector', object_name='isoDirection'),
            FieldSpec('scaleStart', 'Scale Start', '0', object_name='isoScaleStart'),
            FieldSpec('scaleDuration', 'Scale Duration', '600', object_name='isoScaleDuration'),
            FieldSpec('lambda', 'Lambda', '0.5', object_name='isoLambda'),
            FieldSpec('value', 'Value', (0, 0, 0), 'vector', object_name='isoValue'),
            FieldSpec('scaleType', 'Scale Ramp Type', 'halfCosineRamp', 'combo',
                      (('halfCosineRamp', 'halfCosineRamp'), ('linearRamp', 'linearRamp'), ('quadraticRamp', 'quadraticRamp'), ('quarterCosineRamp', 'quarterCosineRamp'), ('quarterSineRamp', 'quarterSineRamp')), 'isoScaleType'),
            FieldSpec('UName', 'Velocity Field (blank = U)', '', object_name='isoUName'),
        ),
        'wave_forcing': (
            FieldSpec('liquidPhase', 'Liquid Phase', 'water', object_name='waveLiquid'),
            FieldSpec('origins', 'Origins', '', object_name='waveOrigins'),
            FieldSpec('directions', 'Directions', '', object_name='waveDirections'),
            FieldSpec('scaleStart', 'Scale Start', '0', object_name='waveScaleStart'),
            FieldSpec('scaleDuration', 'Scale Duration', '0.5', object_name='waveScaleDuration'),
            FieldSpec('lambdaCoeff', 'Lambda Coeff', '5', object_name='waveLambda'),
            FieldSpec('lambdaBoundaryCoeff', 'Lambda Boundary Coeff', '0',
                      object_name='waveLambdaBoundary'),
            FieldSpec('lambdaSpecification', 'Lambda Specification', 'lambdaCoeff',
                      'combo', (('Lambda Coeff (wave-relative)', 'lambdaCoeff'),
                                ('Lambda (absolute)', 'lambda')),
                      'waveLambdaSpec'),
            FieldSpec('lambdaValue', 'Lambda', '0.5', object_name='waveLambdaValue'),
            FieldSpec('writeForceFields', 'Write Force Fields', False, 'bool',
                      object_name='waveWriteForceFields'),
            FieldSpec('scaleType', 'Scale Ramp Type', 'halfCosineRamp', 'combo',
                      (('halfCosineRamp', 'halfCosineRamp'), ('linearRamp', 'linearRamp'), ('quadraticRamp', 'quadraticRamp'), ('quarterCosineRamp', 'quarterCosineRamp'), ('quarterSineRamp', 'quarterSineRamp')), 'waveScaleType'),
            FieldSpec('UName', 'Velocity Field (blank = U)', '', object_name='waveUName'),
        ),
        # GAP-V04-12: verticalDamping.C:45-79, forcing.C:45-103 (lambda [1/s] required;
        # lambdaBoundary default 0, writeForceFields default false, U default "U").
        'vertical_damping': (
            FieldSpec('origin', 'Origin [m]', (0, 0, 0), 'vector', object_name='vdOrigin'),
            FieldSpec('direction', 'Direction', (1, 0, 0), 'vector', object_name='vdDirection'),
            FieldSpec('scaleType', 'Scale Ramp Type', 'halfCosineRamp', 'combo',
                      (('halfCosineRamp', 'halfCosineRamp'), ('linearRamp', 'linearRamp'), ('quadraticRamp', 'quadraticRamp'), ('quarterCosineRamp', 'quarterCosineRamp'), ('quarterSineRamp', 'quarterSineRamp')), 'vdScaleType'),
            FieldSpec('scaleStart', 'Scale Start [m]', '0', object_name='vdScaleStart'),
            FieldSpec('scaleDuration', 'Scale Duration [m]', '600', object_name='vdScaleDuration'),
            FieldSpec('lambda', 'Lambda (damping coefficient) [1/s]', '1', object_name='vdLambda'),
            FieldSpec('lambdaBoundary', 'Lambda Boundary [1/s] (blank = 0)', '',
                      object_name='vdLambdaBoundary', omit_blank=True),
            FieldSpec('writeForceFields', 'Write Force Fields', False, 'bool',
                      object_name='vdWriteForceFields'),
            FieldSpec('UName', 'Velocity Field (blank = U)', '', object_name='vdUName'),
        ),
        'ou_force': (
            FieldSpec('sigma', 'Sigma', '0.090295', object_name='ouSigma'),
            FieldSpec('alpha', 'Alpha', '0.81532', object_name='ouAlpha'),
            FieldSpec('kUpper', 'kUpper', '10', object_name='ouKUpper'),
            FieldSpec('kLower', 'kLower', '7', object_name='ouKLower'),
        ),
        'zero_d': (
            FieldSpec('pressure', 'Pressure', '101325', object_name='zeroDPressure'),),
        # GAP-V04-2: buoyancyEnergy.C:51-60; GAP-V04-13: viscousHeating.C:50-53
        'buoyancy_energy': (
            FieldSpec('phase', 'Phase (blank = none)', '', object_name='buoyancyEnergyPhase'),
            FieldSpec('UName', 'Velocity Field (blank = U)', '', object_name='buoyancyEnergyUName'),
        ),
        'viscous_heating': (
            FieldSpec('phase', 'Phase (blank = none)', '', object_name='viscousHeatingPhase'),),
        # GAP-V04-7: heatTransfer.C:53-68 (+ heatTransferAv.C:50-56, htc models
        # constant.C:62, function1.C:52-66, variable.C:54-60), as inter_region_heat
        'heat_transfer': (
            FieldSpec('cellZone', 'Cell Zone', 'all', object_name='htCellZone'),
            FieldSpec('semiImplicit', 'Semi-implicit', False, 'bool', object_name='htSemi'),
            FieldSpec('Ta', 'Ambient Temperature Ta [K]', '', object_name='htTa'),
            FieldSpec('Av', 'Av, area per unit volume [1/m]', '', object_name='htAv'),
            FieldSpec('AoV', 'AoV [1/m] (used when Av is blank)', '', object_name='htAoV'),
            FieldSpec('heatTransferCoefficientModel', 'Heat Transfer Coefficient Model', 'constant',
                      'combo', (('constant', 'constant'), ('function1', 'function1'),
                                ('variable', 'variable')), 'htHtcModel'),
            FieldSpec('htc', 'htc [W/m^2/K] (constant)', '', object_name='htHtc'),
            FieldSpec('htcFunc', 'htcFunc (function1 of |U|)', '', object_name='htHtcFunc'),
            FieldSpec('htcU', 'U field name (function1, variable; blank = U)', '', object_name='htHtcU'),
            FieldSpec('htcA', 'a (variable)', '', object_name='htHtcA'),
            FieldSpec('htcB', 'b (variable)', '', object_name='htHtcB'),
            FieldSpec('htcC', 'c (variable)', '', object_name='htHtcC'),
            FieldSpec('htcL', 'L [m] (variable)', '', object_name='htHtcL'),
            FieldSpec('htcPr', 'Pr (variable)', '', object_name='htHtcPr'),
            FieldSpec('phase', 'Phase (blank = none)', '', object_name='htPhase'),
            FieldSpec('TName', 'Temperature Field (blank = T)', '', object_name='htTName'),
        ),
        # GAP-V04-14: zeroDimensionalMassSource.C:45-57 (Function1, [kg/s])
        'zero_d_mass_source': (
            FieldSpec('massFlowRate', 'Mass Flow Rate [kg/s]', '1e-4',
                      object_name='zeroDMassFlowRate'),),
        'xi_ignition': (
            FieldSpec('type', 'Ignition Type', 'bXiIgnited', 'combo', (
                ('bXiIgnited', 'bXiIgnited'),
                ('constantbXiIgnition', 'constantbXiIgnition'),
                ('multiCycleConstantbXiIgnition', 'multiCycleConstantbXiIgnition')),
                'xiIgnitionType'),
            FieldSpec('cellZone', 'Ignition Cell Zone', 'ignition', object_name='xiIgnitionCellZone'),
            FieldSpec('start', 'Ignition Start', '-15', object_name='xiIgnitionStart'),
            FieldSpec('duration', 'Ignition Duration', '20', object_name='xiIgnitionDuration'),
            FieldSpec('strength', 'Ignition Strength', '2', object_name='xiIgnitionStrength'),
            FieldSpec('period', 'Ignition Period [CAD]', '720', object_name='xiIgnitionPeriod'),
            FieldSpec('combustionDuration', 'Combustion Duration [CAD]', '245', object_name='xiIgnitionCombustionDuration'),
            FieldSpec('xiCorr/type', 'XiCorr Type', 'spherical', 'combo',
                      (('spherical', 'spherical'), ('cylindrical', 'cylindrical')), 'xiCorrType'),
            FieldSpec('xiCorr/cellZone', 'XiCorr Cell Zone', 'all', object_name='xiCorrCellZone'),
            FieldSpec('xiCorr/thickness', 'XiCorr Thickness [m]', '0.001', object_name='xiCorrThickness'),
            FieldSpec('xiCorr/cylinderFraction', 'XiCorr Cylinder Fraction', '0.25', object_name='xiCorrCylinderFraction'),
            FieldSpec('xiCorr/bMin', 'XiCorr bMin (blank = 0.001)', '', object_name='xiCorrBMin', omit_blank=True),
            FieldSpec('xiCorr/sphereFraction', 'XiCorr Sphere Fraction (spherical)', '', object_name='xiCorrSphereFraction', omit_blank=True),
        ),
        'inter_region_heat': (
            FieldSpec('nbrRegion', 'Neighbour Region', '', object_name='irhtNbr'),
            FieldSpec('master', 'Master', False, 'bool', object_name='irhtMaster'),
            FieldSpec('interpolationMethod', 'Interpolation Method', 'intersection', object_name='irhtInterp'),
            FieldSpec('semiImplicit', 'Semi-implicit', False, 'bool', object_name='irhtSemi'),
            # SMC-001/002: master-side area per unit volume + heat transfer
            # coefficient model (blank = not written).
            FieldSpec('Av', 'Av (area per unit volume)', '', object_name='irhtAv'),
            FieldSpec('AoV', 'AoV (used when Av is blank)', '', object_name='irhtAoV'),
            FieldSpec('heatTransferCoefficientModel', 'Heat Transfer Coefficient Model', '',
                      'combo', (('(not written)', ''), ('constant', 'constant'),
                                ('function1', 'function1'), ('function2', 'function2'),
                                ('variable', 'variable')), 'irhtHtcModel'),
            FieldSpec('htc', 'htc (constant)', '', object_name='irhtHtc'),
            FieldSpec('htcFunc', 'htcFunc (function1 / function2)', '', object_name='irhtHtcFunc'),
            FieldSpec('htcU', 'U field name (function1/2, variable)', '', object_name='irhtHtcU'),
            FieldSpec('htcUNbr', 'UNbr field name (function2)', '', object_name='irhtHtcUNbr'),
            FieldSpec('htcA', 'a (variable)', '', object_name='irhtHtcA'),
            FieldSpec('htcB', 'b (variable)', '', object_name='irhtHtcB'),
            FieldSpec('htcC', 'c (variable)', '', object_name='irhtHtcC'),
            FieldSpec('htcL', 'L (variable)', '', object_name='irhtHtcL'),
            FieldSpec('htcPr', 'Pr (variable)', '', object_name='irhtHtcPr'),
            # MA-069 (interRegionHeatTransfer.C:57-58): T=...; TNbr=... (blank = T)
            FieldSpec('fieldNames', 'Field names (T=..; TNbr=..)', '', object_name='irhtFieldNames'),
        ),
        'inter_region_porosity': (
            FieldSpec('nbrRegion', 'Neighbour Region', '', object_name='irpfNbr'),
            FieldSpec('interpolationMethod', 'Interpolation Method', 'intersection', object_name='irpfInterp'),
            FieldSpec('d', 'd', (0, 0, 0), 'vector', object_name='irpfD'),
            FieldSpec('f', 'f', (0, 0, 0), 'vector', object_name='irpfF'),
            FieldSpec('origin', 'Origin', (0, 0, 0), 'vector', object_name='irpfOrigin'),
            FieldSpec('e1', 'e1', (0, 1, 0), 'vector', object_name='irpfE1'),
            FieldSpec('e2', 'e2', (0, 0, 1), 'vector', object_name='irpfE2'),
            # MA-069 (interRegionPorosityForce.C:56 U; coordinateSystemNew.C:36-41)
            FieldSpec('fieldNames', 'Field names (U=..)', '', object_name='irpfFieldNames'),
            FieldSpec('coordinateSystemName', 'Global coordinate system (blank = inline e1/e2)', '',
                      object_name='irpfCoordinateSystem'),
        ),
    }


# FF-0315 (2026-11-19): the leaves OpenFOAM 13 reads as a dimensionedScalar, so a text that is
# not a number (or a $parameter) stops the solver at read time.  (leaf, required, v13 source,
# shown only when {leaf: value}); a blank optional leaf is not written.  Appended at the tail:
# line 231 (Ta) is register-cited (FF-H712).
NUMBER_LEAVES = {
    'heat_transfer': (
        ('Ta', True, 'src/fvModels/interRegion/heatTransfer/heatTransfer.C:61', None),
        ('Av', False, 'src/fvModels/interRegion/heatTransfer/heatTransferAv/heatTransferAv.C:50-53', None),
        ('AoV', False, 'src/fvModels/interRegion/heatTransfer/heatTransferAv/heatTransferAv.C:55-58', None),
        ('htc', True, 'src/fvModels/interRegion/heatTransferCoefficientModels/constant/constant.C:62-84',
         {'heatTransferCoefficientModel': 'constant'}),
    ),
}


# FF-0790 (appended so no cited line moves, FF-H712): coefficientPhaseChange reads the optional
# `specie` / `species` (v13 src/fvModels/general/phaseChange/coefficientPhaseChange.C:110,
# phaseChange.C:95-118), and phaseChange::setSpecies (phaseChange.C:179-217) needs it when a phase
# is multicomponent. Blank = not written (two pure phases).
PC_SPECIES_SPEC = FieldSpec('species', 'Species (coefficient phase change; blank for pure phases)', '',
                            object_name='pcSpecies', omit_blank=True)
_editor_specs_before_ff0790 = editor_specs


def editor_specs():  # noqa: F811
    specs = _editor_specs_before_ff0790()
    specs['phase_change'] = tuple(specs['phase_change']) + (PC_SPECIES_SPEC,)
    return specs


# DF-01 (GW.6, owner yes 2026-12-07): heatTransfer reads Av, else AoV, else an Av / AoV field
# file; with none of them it stops (v13 src/fvModels/interRegion/heatTransfer/heatTransferAv/
# heatTransferAv.C:50-73, fatal :69-73). FoamFlow writes no Av / AoV field file, so an enabled
# group needs one of the two numbers. (group: (leaves, v13 source))
ONE_OF_LEAVES = {
    'heat_transfer': (('Av', 'AoV'),
                      'src/fvModels/interRegion/heatTransfer/heatTransferAv/heatTransferAv.C:50-73'),
}
