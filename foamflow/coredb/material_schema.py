#!/usr/bin/env python
# -*- coding: utf-8 -*-

from dataclasses import dataclass

from xml.sax.saxutils import escape

import foamflow.coredb.libdb as xml
from foamflow.base.material.database import materialsBase
from foamflow.base.material.material import MaterialType


@dataclass
class Specifications:
    density: str = 'constant'
    specificHeat: str = 'constant'
    transport: str = 'constant'


@dataclass
class JanafSpecificHeat:
    lowTemperature: str = '200'
    commonTemperature: str = '1000'
    highTemperature: str = '6000'
    lowCoefficients: str = '0 0 0 0 0 0 0'
    highCoefficients: str = '0 0 0 0 0 0 0'


@dataclass
class CrossViscosity:
    zeroShearViscosity: str = '1e-01'
    infiniteShearViscosity: str = '1.5e-05'
    naturalTime: str = '1'
    powerLawIndex: str = '0.5'

    def toXML(self):
        return f'''<cross xmlns="https://foamflow.org">
                    <zeroShearViscosity>{self.zeroShearViscosity}</zeroShearViscosity>
                    <infiniteShearViscosity>{self.infiniteShearViscosity}</infiniteShearViscosity>
                    <naturalTime>{self.naturalTime}</naturalTime>
                    <powerLawIndex>{self.powerLawIndex}</powerLawIndex>
                   </cross>'''


@dataclass
class HerschelBulkleyViscosity:
    zeroShearViscosity: str = '1.5e-04'
    yieldStressThreshold: str = '1.75e-05'
    consistencyIndex: str = '8.9721e-3'
    powerLawIndex: str = '0.8601'

    def toXML(self):
        return f'''<herschelBulkley xmlns="https://foamflow.org">
                    <zeroShearViscosity>{self.zeroShearViscosity}</zeroShearViscosity>
                    <yieldStressThreshold>{self.yieldStressThreshold}</yieldStressThreshold>
                    <consistencyIndex>{self.consistencyIndex}</consistencyIndex>
                    <powerLawIndex>{self.powerLawIndex}</powerLawIndex>
                   </herschelBulkley>'''


@dataclass
class CarreauViscosity:
    zeroShearViscosity: str = ''    # NEW-DF-X3: no default in v13 (see the note at the end of the file)
    infiniteShearViscosity: str = ''
    relaxationTime: str = ''
    powerLawIndex: str = ''
    linearityDeviation: str = '2'   # DF-20: v13 BirdCarreau a default 2 (BirdCarreau.C:64)

    def toXML(self):
        return f'''<carreau xmlns="https://foamflow.org">
                    <zeroShearViscosity>{self.zeroShearViscosity}</zeroShearViscosity>
                    <infiniteShearViscosity>{self.infiniteShearViscosity}</infiniteShearViscosity>
                    <relaxationTime>{self.relaxationTime}</relaxationTime>
                    <powerLawIndex>{self.powerLawIndex}</powerLawIndex>
                    <linearityDeviation>{self.linearityDeviation}</linearityDeviation>
                   </carreau>'''


@dataclass
class NonNewtonianPowerLawViscosity:
    maximumViscosity: str = '1e-03'
    minimumViscosity: str = '1e-06'
    consistencyIndex: str = '8.42'
    powerLawIndex: str = '0.61'

    def toXML(self):
        return f'''<nonNewtonianPowerLaw xmlns="https://foamflow.org">
                    <maximumViscosity>{self.maximumViscosity}</maximumViscosity>
                    <minimumViscosity>{self.minimumViscosity}</minimumViscosity>
                    <consistencyIndex>{self.consistencyIndex}</consistencyIndex>
                    <powerLawIndex>{self.powerLawIndex}</powerLawIndex>
                   </nonNewtonianPowerLaw>'''


@dataclass
class CassonViscosity:
    """Shear-thinning law for blood and similar suspensions.

    The defaults are the blood specification v13 documents in Casson.H, copied
    exactly rather than rounded -- nuMin is 3.9047e-6, not 3.9e-6.

    read() takes exactly m, tau0, nuMin and nuMax from CassonCoeffs;
    nu = max(nuMin, min(nuMax, (sqrt(tau0/strainRate) + sqrt(m))^2)), which is
    why nuMax is the zero-shear limit CoreDBReader reports as nu0.
    """
    m: str = '3.934986e-6'
    tau0: str = '2.9032e-6'
    minimumViscosity: str = '3.9047e-6'
    maximumViscosity: str = '13.3333e-6'

    def toXML(self):
        return f'''<casson xmlns="https://foamflow.org">
                    <m>{self.m}</m>
                    <tau0>{self.tau0}</tau0>
                    <minimumViscosity>{self.minimumViscosity}</minimumViscosity>
                    <maximumViscosity>{self.maximumViscosity}</maximumViscosity>
                   </casson>'''


@dataclass
class StrainRateFunctionViscosity:
    """An arbitrary measured rheology curve, nu as a Function1 of strain rate.

    The default is a two-point table rather than a constant: a constant nu is
    just a Newtonian fluid, so it would make the model a no-op and hide a
    mis-selection.
    """
    def toXML(self):
        return '''<strainRateFunction xmlns="https://foamflow.org">
                    <function>
                      <type>table</type>
                      <constant>1e-06</constant>
                      <table>
                        <row><t>0</t><v>1e-05</v></row>
                        <row><t>100</t><v>1e-06</v></row>
                      </table>
                    </function>
                   </strainRateFunction>'''


@dataclass
class ViscosityProperties:
    crossViscosity: CrossViscosity
    hershelBulkleyViscosity: HerschelBulkleyViscosity
    carreauViscosity: CarreauViscosity
    nonNewtonianPowerLawViscosity: NonNewtonianPowerLawViscosity
    cassonViscosity: CassonViscosity
    strainRateFunctionViscosity: StrainRateFunctionViscosity


@dataclass
class MaterialDefaults:
    specifications: Specifications
    viscosityProperties: ViscosityProperties


_defaultSpecification = Specifications()
_defaultsViscosityProperties = ViscosityProperties(crossViscosity=CrossViscosity(),
                                                   hershelBulkleyViscosity=HerschelBulkleyViscosity(),
                                                   carreauViscosity=CarreauViscosity(),
                                                   nonNewtonianPowerLawViscosity=NonNewtonianPowerLawViscosity(),
                                                   cassonViscosity=CassonViscosity(),
                                                   strainRateFunctionViscosity=StrainRateFunctionViscosity())

@dataclass
class TypeProperties:
    type: MaterialType
    mixtureID: str=None  # For specie


def _propertyElement(name,value):
    return '' if value is None else f"<{name}>{value}</{name}>"


def _janafXML(base):
    """Emit the specificHeat/janaf block from the material's janafOld data
    (real NASA 7-coefficient polynomials). Falls back to the legacy
    zero-coefficient block with standard temperature bounds when a material
    carries no janaf data, so non-combustion materials are unchanged. The
    thermophysicalProperties writer reads these back to emit low/highCpCoeffs."""
    j = base.get('janafOld') or {}
    low = list(j.get('lowCoefficients') or [])
    high = list(j.get('highCoefficients') or [])
    has_data = any(float(c) != 0 for c in low + high)

    if not has_data:
        return ("<janaf>"
                "<lowTemperature>200</lowTemperature>"
                "<commonTemperature>1000</commonTemperature>"
                "<highTemperature>6000</highTemperature>"
                "<lowCoefficients>0 0 0 0 0 0 0</lowCoefficients>"
                "<highCoefficients>0 0 0 0 0 0 0</highCoefficients>"
                "</janaf>")

    # 0 is a valid lower bound (matches the OF13 combustion tutorials); common
    # and high bounds must be positive, so guard those against unset (0) values.
    lowT = j.get('lowTemperature', 200)
    commonT = j.get('commonTemperature') or 1000
    highT = j.get('highTemperature') or 5000
    return ("<janaf>"
            f"<lowTemperature>{lowT}</lowTemperature>"
            f"<commonTemperature>{commonT}</commonTemperature>"
            f"<highTemperature>{highT}</highTemperature>"
            f"<lowCoefficients>{' '.join(str(c) for c in low)}</lowCoefficients>"
            f"<highCoefficients>{' '.join(str(c) for c in high)}</highCoefficients>"
            "</janaf>")


def _pengRobinsonXML(values):
    return ("<pengRobinsonParameters>"
            f"  <criticalTemperature>{values['criticalTemperature']}</criticalTemperature>"
            f"  <criticalPressure>{values['criticalPressure']}</criticalPressure>"
            f"  <criticalSpecificVolume>{round(1 / float(values['criticalSpecificVolume']), 4)}</criticalSpecificVolume>"
            f"  <acentricFactor>{values['acentricFactor']}</acentricFactor>"
            "</pengRobinsonParameters>")


def _boussinesqXML():
    return ('<boussinesq xmlns="https://foamflow.org">'
            '   <rho0>1</rho0>'
            '   <T0>300</T0>'
            '   <beta>3e-03</beta>'
            '</boussinesq>')


def _perfectFluidXML():
    return ('<perfectFluid xmlns="https://foamflow.org">'
            '   <rho0>997</rho0>'
            '   <T>288</T>'
            '   <beta>4.609e-10</beta>'
            '</perfectFluid>')


def _rPolynomialXML():
    return ('<rPolynomial xmlns="https://foamflow.org">'
            '   <C>0 0 0 0 0</C>'
            '</rPolynomial>')


def _transportXML(phase, specification, values, viscosityProperties):
    def sutherland(values_):
        # v13's sutherland transport reads Pr as a model input alongside As/Ts.
        # materials.yaml carries no Prandtl column, so default to 0.7 (air is
        # ~0.71); the Materials dialog exposes it for cases that need another
        # value, e.g. biconic25-55Run35 at 0.72.
        return ("<sutherland>"
                f"  <coefficient>{values_['sutherlandCoefficient']}</coefficient>"
                f"  <temperature>{values_['sutherlandTemperature']}</temperature>"
                f"  <prandtlNumber>{values_.get('sutherlandPrandtlNumber', '0.7')}</prandtlNumber>"
                "</sutherland>")

    return ("<transport>"
            f"  <specification>{specification}</specification>"
            f"  <viscosity>{values['viscosity']}</viscosity>"
            f"  <thermalConductivity>{values['thermalConductivity']}</thermalConductivity>"
            "   <polynomial><viscosity>0</viscosity><thermalConductivity>0</thermalConductivity></polynomial>"
            f"  {sutherland(values) if phase == 'gas' else ''}"
            f"  {viscosityProperties.crossViscosity.toXML() if phase == 'liquid' else ''}"
            f"  {viscosityProperties.hershelBulkleyViscosity.toXML() if phase == 'liquid' else ''}"
            f"  {viscosityProperties.carreauViscosity.toXML() if phase == 'liquid' else ''}"
            f"  {viscosityProperties.nonNewtonianPowerLawViscosity.toXML() if phase == 'liquid' else ''}"
            f"  {viscosityProperties.cassonViscosity.toXML() if phase == 'liquid' else ''}"
            f"  {viscosityProperties.strainRateFunctionViscosity.toXML() if phase == 'liquid' else ''}"
            "</transport>")


def _typeXML(type, typeProperties):
    if type == MaterialType.MIXTURE:
        return ('<mixture><massDiffusivity></massDiffusivity><primarySpecie>0</primarySpecie>'
                '<transportModel>multicomponentMixture</transportModel></mixture>')

    if type == MaterialType.SPECIE:
        return f'<specie><mixture>{typeProperties.mixtureID}</mixture></specie>'

    return None


def _materialXML(mid: str, name: str, base: dict, defaults: MaterialDefaults, typeProperties: TypeProperties):
    type_ = typeProperties.type
    specifications = defaults.specifications

    phase = base['phase']
    chemicalFormula = (f"<chemicalFormula>{escape(base['chemicalFormula'])}</chemicalFormula>"
                       if base.get('chemicalFormula', None) else '')

    typeXML = _typeXML(type_, typeProperties)  # PF-13: <thermal> holds no Cv and no kappa; the structural writer reads specificHeat/constant and transport/thermalConductivity

    xml = f'''
        <material mid="{mid}" xmlns="https://foamflow.org">
            <name>{name}</name>
            <type>{type_.value}</type>
            {chemicalFormula}
            <phase>{phase}</phase>
            {_propertyElement('molecularWeight', base.get('molecularWeight', None))}
            {_propertyElement('emissivity', base.get('emissivity', None))}
            <density>
                <specification>{specifications.density}</specification>
                <constant>{base['density']}</constant>
                <polynomial>0</polynomial>
                {_rPolynomialXML() if type_ != MaterialType.MIXTURE else ''}
                {_boussinesqXML() if type_ != MaterialType.MIXTURE and phase == 'gas' else ''}
                {_perfectFluidXML() if type_ != MaterialType.MIXTURE and phase == 'liquid' else ''}
            </density>
            <specificHeat>
                <specification>{specifications.specificHeat}</specification>
                <constant>{base['specificHeat']}</constant>
                <polynomial>0</polynomial>
                {_janafXML(base)}
            </specificHeat>
            {_transportXML(phase, specifications.transport, base, defaults.viscosityProperties)}
            {'' if typeXML is None else typeXML}
            <mechanical>
                {_propertyElement('youngsModulus', base.get('youngsModulus', base.get('E')))}
                {_propertyElement('poissonsRatio', base.get('poissonsRatio', base.get('nu')))}
            </mechanical>
            <thermal>


                <thermalExpansionCoeff>{base.get('thermalExpansionCoeff', base.get('alpha', '1.1e-05' if phase == 'solid' else ''))}</thermalExpansionCoeff>
                <referenceTemperature>{base.get('referenceTemperature', '300')}</referenceTemperature>
            </thermal>
            <criticalTemperature>{base['criticalTemperature']}</criticalTemperature>
            <criticalPressure>{base['criticalPressure']}</criticalPressure>
            <criticalSpecificVolume>{base['criticalSpecificVolume']}</criticalSpecificVolume>
            <tripleTemperature>{base['tripleTemperature']}</tripleTemperature>
            <triplePressure>{base['triplePressure']}</triplePressure>
            <normalBoilingTemperature>{base['normalBoilingTemperature']}</normalBoilingTemperature>
            <standardStateEnthalpy>{base['standardStateEnthalpy']}</standardStateEnthalpy>
            <referenceTemperature>{base['referenceTemperature']}</referenceTemperature>
            <acentricFactor>{base['acentricFactor']}</acentricFactor>
            <saturationPressure>
                <type>constant</type>
                <constant>{base['saturationPressure']}</constant>
            </saturationPressure>
            <enthalpyOfVaporization>
                <type>constant</type>
                <constant>{base['enthalpyOfVaporization']}</constant>
            </enthalpyOfVaporization>
            <dropletSurfaceTension>
                <type>constant</type>
                <constant>{base['dropletSurfaceTension']}</constant>
            </dropletSurfaceTension>
        </material>
    '''

    return xml


class MaterialSchema:
    @classmethod
    def newNonMixture(cls, mid: str, name: str, baseName: str):
        return xml.createElement(
            _materialXML(mid, name, materialsBase.getMaterial(baseName),
                         MaterialDefaults(_defaultSpecification, _defaultsViscosityProperties),
                         TypeProperties(MaterialType.NONMIXTURE)))

    @classmethod
    def newMixture(cls, mid: str, name: str, specieBaseName: str):
        base = materialsBase.getMixture()
        base['phase'] = materialsBase.getMaterial(specieBaseName)['phase']

        return xml.createElement(
            _materialXML(mid, name, base,
                         MaterialDefaults(_defaultSpecification, _defaultsViscosityProperties),
                         TypeProperties(MaterialType.MIXTURE)))

    @classmethod
    def newSpecie(cls, mid: str, name: str, baseName: str, defaults: MaterialDefaults, mixtureID: str):
        return xml.createElement(
            _materialXML(mid, name, materialsBase.getMaterial(baseName), defaults,
                         TypeProperties(MaterialType.SPECIE, mixtureID)))

    @classmethod
    def defaultsToInherit(cls, mixture):
        # W4 Phase D. Every liquid viscosity model the material carries
        # (dataclasses.fields(ViscosityProperties): cross ... casson,
        # strainRateFunction) is inherited from the mixture as the mixture holds
        # it. The four-model hand list this replaces omitted casson and
        # strainRateFunction, so building ViscosityProperties raised TypeError
        # and no liquid mixture could be created.
        viscosityProperties = None
        if xml.getText(mixture, 'phase') == 'liquid':
            import dataclasses
            transport = xml.getElement(mixture, 'transport')
            viscosityProperties = ViscosityProperties(**{
                f.name: _InheritedViscosity(transport, getattr(_defaultsViscosityProperties, f.name))
                for f in dataclasses.fields(ViscosityProperties)})

        return MaterialDefaults(specifications=Specifications(
            density=xml.getText(mixture, 'density/specification'),
            specificHeat=xml.getText(mixture, 'specificHeat/specification'),
            transport=xml.getText(mixture, 'transport/specification')
        ),
            viscosityProperties=viscosityProperties)


class _InheritedViscosity:
    """One viscosity model of a mixture's ``transport``, inherited by a specie
    as the mixture holds it (the whole element, so every coefficient -- and a
    Function1 such as strainRateFunction's -- is kept). A mixture saved before
    the model existed (minOccurs=0) gives the model's default."""

    def __init__(self, transport, default):
        from lxml import etree
        self.default = default
        self.tag = etree.QName(etree.fromstring(default.toXML())).localname
        self.element = None if transport is None else xml.getElement(transport, self.tag)

    def toXML(self):
        from lxml import etree
        if self.element is None:
            return self.default.toXML()
        return etree.tostring(self.element, with_tail=False, encoding='unicode')


def newLibraryElement(mid: str, name: str, base: dict, materialType, mixtureID=None, defaults=None):
    """A material element built from a fully stated ``base`` (not a classic yaml key): the
    Add-to-case path of the material library (06_INTEGRATION_PLAN.md section 3)."""
    return xml.createElement(
        _materialXML(mid, name, base,
                     defaults or MaterialDefaults(_defaultSpecification, _defaultsViscosityProperties),
                     TypeProperties(materialType, mixtureID)))


# NEW-DF-X3 (GW.6 lane A, owner yes 2026-12-07): CarreauViscosity's nu0 / nuInf / k / n start empty. v13 BirdCarreau
# reads nuInf, k (or tauStar) and n with no default (BirdCarreau.C:84-95) and nu0 is the material's Newtonian viscosity
# (physicalProperties, mandatory); the blood-fit tutorial values are dialog placeholders only. a keeps the v13 default
# 2 (DF-20, BirdCarreau.C:64). Note appended here so no register-cited line moves.
