#!/usr/bin/env python
# -*- coding: utf-8 -*-

from __future__ import annotations
from math import sqrt

import logging
import re
from uuid import UUID, uuid4

from lxml import etree
import pandas as pd

from foamflow.coredb.libdb import E

from resources import resource

logger = logging.getLogger(__name__)

_ns = 'https://foamflow.org'
_nsmap = {'': _ns}

MATERIALS_PATH = 'materials.csv'


def _addShowChartAndWriteIntervalV1(parent):
    if parent.find('showChart', namespaces=_nsmap) is None:
        logger.debug(f'    Adding showChart to {parent}')
        child = etree.Element(f'{{{_ns}}}showChart')
        child.text = 'false'
        parent.insert(1, child)

    if parent.find('writeInterval', namespaces=_nsmap) is None:
        logger.debug(f'    Adding writeInterval to {parent}')
        child = etree.Element(f'{{{_ns}}}writeInterval')
        child.text = '1'
        parent.insert(2, child)


def getFileData(path, key):
    if key is None:
        return None

    key = key.strip()
    with pd.HDFStore(path) as store:
        if f'/{key}' in store.keys():
            return store.get(key).astype(str)
        else:
            return None


def _version_1(root: etree.Element, path):
    logger.debug('  Upgrading to v2')
    # print(etree.tostring(root, xml_declaration=True, encoding='UTF-8'))

    for p in root.findall('materials/material/density', namespaces=_nsmap):
        if p.find('polynomial', namespaces=_nsmap) is None:
            logger.debug(f'    Adding polynomial to {p}')
            # Add "polynomial" at the end of child elements
            etree.SubElement(p, f'{{{_ns}}}polynomial').text = ''

    for p in root.findall('regions/region/cellZones/cellZone/actuatorDisk', namespaces=_nsmap):
        if p.find('upstreamPoint', namespaces=_nsmap) is None:
            e = etree.fromstring('''
                <upstreamPoint xmlns="https://foamflow.org">
                    <x>0</x>
                    <y>0</y>
                    <z>0</z>
                </upstreamPoint>
            ''')
            p.insert(4, e)

    for p in root.findall('monitors/forces/forceMonitor', namespaces=_nsmap):
        _addShowChartAndWriteIntervalV1(p)

    for p in root.findall('monitors/points/pointMonitor', namespaces=_nsmap):
        _addShowChartAndWriteIntervalV1(p)

    for p in root.findall('monitors/surfaces/surfaceMonitor', namespaces=_nsmap):
        _addShowChartAndWriteIntervalV1(p)

        e = p.find('reportType', namespaces=_nsmap)
        if e.text == 'flowRate':
            logger.debug(f'    Changing flowRate to massFlowRate in {p}')
            e.text = 'massFlowRate'

    for p in root.findall('monitors/volumes/volumeMonitor', namespaces=_nsmap):
        _addShowChartAndWriteIntervalV1(p)

    # print(etree.tostring(root, xml_declaration=True, encoding='UTF-8'))
    root.set('version', '2')


def _version_2(root: etree.Element, path):
    logger.debug('  Upgrading to v3')

    # print(etree.tostring(root, xml_declaration=True, encoding='UTF-8'))


    for p in root.findall('regions/region', namespaces=_nsmap):
        if p.find('secondaryMaterials', namespaces=_nsmap) is None:
            logger.debug(f'    Adding "secondaryMaterials" to {p}')
            e = etree.Element(f'{{{_ns}}}secondaryMaterials')
            p.insert(2, e)
        if p.find('phaseInteractions', namespaces=_nsmap) is None:
            logger.debug(f'    Adding "phaseInteractions" to {p}')
            e = etree.fromstring('''
                <phaseInteractions xmlns="https://foamflow.org">
                    <surfaceTensions><material1/><material2/><surfaceTension/></surfaceTensions>
                </phaseInteractions>
            ''')
            p.insert(3, e)

    for p in root.findall('regions/region/cellZones/cellZone/sourceTerms', namespaces=_nsmap):
        if p.find('materials', namespaces=_nsmap) is None:
            logger.debug(f'    Adding "materials" to {p}')
            e = etree.Element(f'{{{_ns}}}materials')
            p.insert(1, e)

    for p in root.findall('regions/region/boundaryConditions/boundaryCondition', namespaces=_nsmap):
        if p.find('volumeFractions', namespaces=_nsmap) is None:
            logger.debug(f'    Adding "volumeFractions" to {p}')
            etree.SubElement(p, f'{{{_ns}}}volumeFractions')

    for p in root.findall('regions/region/boundaryConditions/boundaryCondition/wall', namespaces=_nsmap):
        if p.find('wallAdhesions', namespaces=_nsmap) is None:
            logger.debug(f'    Adding "wallAdhesions" to {p}')
            e = etree.fromstring('''
                <wallAdhesions xmlns="https://foamflow.org">
                    <model>none</model>
                    <limit>none</limit>
                </wallAdhesions>
            ''')
            p.append(e)

    for p in root.findall('numericalConditions/underRelaxationFactors', namespaces=_nsmap):
        if p.find('volumeFraction', namespaces=_nsmap) is None:
            logger.debug(f'    Adding "volumeFraction" to {p}')
            etree.SubElement(p, f'{{{_ns}}}volumeFraction').text = '0.7'
            etree.SubElement(p, f'{{{_ns}}}volumeFractionFinal').text = '1'

    # MRMP / FF-0841: the creation of /numericalConditions/multiphase was removed here (the block is per
    # region now, regions/region/multiphase/numerics; no old-project shim); lines kept so register
    # citations still land.
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #

    for p in root.findall('numericalConditions/convergenceCriteria', namespaces=_nsmap):
        if p.find('volumeFraction', namespaces=_nsmap) is None:
            logger.debug(f'    Adding "volumeFraction" to {p}')
            e = etree.fromstring('''
                <volumeFraction xmlns="https://foamflow.org">
                    <absolute>0.001</absolute>
                    <relative>0.05</relative>
                </volumeFraction>
            ''')
            p.append(e)

    if (p := root.find('initialization/initialValues', namespaces=_nsmap)) is not None:
        ux = p.find('velocity/x', namespaces=_nsmap).text
        uy = p.find('velocity/y', namespaces=_nsmap).text
        uz = p.find('velocity/z', namespaces=_nsmap).text
        pr = p.find('pressure', namespaces=_nsmap).text
        t = p.find('temperature', namespaces=_nsmap).text
        v = p.find('scaleOfVelocity', namespaces=_nsmap).text
        i = p.find('turbulentIntensity', namespaces=_nsmap).text
        b = p.find('turbulentViscosity', namespaces=_nsmap).text

        e = root.find('initialization', namespaces=_nsmap)
        root.remove(e)

        for p in root.findall('regions/region', namespaces=_nsmap):
            logger.debug(f'    Adding "initialization" to {p}')
            e = etree.fromstring(f'''
                    <initialization xmlns="https://foamflow.org">
                        <initialValues>
                            <velocity><x>{ux}</x><y>{uy}</y><z>{uz}</z></velocity>
                            <pressure>{pr}</pressure>
                            <temperature>{t}</temperature>
                            <scaleOfVelocity>{v}</scaleOfVelocity>
                            <turbulentIntensity>{i}</turbulentIntensity>
                            <turbulentViscosity>{b}</turbulentViscosity>
                            <volumeFractions></volumeFractions>
                        </initialValues>
                        <advanced>
                            <sections></sections>
                        </advanced>
                    </initialization>
                ''')
            p.append(e)

    for p in root.findall('runCalculation/runConditions', namespaces=_nsmap):
        if p.find('VoFMaxCourantNumber', namespaces=_nsmap) is None:
            logger.debug(f'    Adding "VoFMaxCourantNumber" to {p}')
            e = etree.Element(f'{{{_ns}}}VoFMaxCourantNumber')
            e.text = '1'
            p.insert(4, e)

    for p in root.findall('materials/material', namespaces=_nsmap):
        if (e := p.find('surfaceTension', namespaces=_nsmap)) is not None:
            p.remove(e)

    if (p := root.find('general/operatingConditions/gravity', namespaces=_nsmap)) is not None:
        p.set('disabled', 'false')
    root.set('version', '3')


def _version_3(root: etree.Element, path):
    logger.debug('  Upgrading to v4')


    if (p := root.find('runCalculation', namespaces=_nsmap)) is not None:
        if p.find('batch', namespaces=_nsmap) is None:
            logger.debug(f'    Adding "batch" to {p}')
            e = etree.fromstring('<batch xmlns="https://foamflow.org"><parameters/></batch>')
            p.append(e)

    if (p := root.find('models/turbulenceModels/k-epsilon/realizable', namespaces=_nsmap)) is not None:
        if p.find('threshold', namespaces=_nsmap) is None:
            e = etree.Element(f'{{{_ns}}}threshold')
            e.text = '60'
            p.append(e)

        if p.find('blendingWidth', namespaces=_nsmap) is None:
            e = etree.Element(f'{{{_ns}}}blendingWidth')
            e.text = '10'
            p.append(e)

    for p in root.findall('regions/region/phaseInteractions/surfaceTensions', namespaces=_nsmap):
        e1 = p.find('material1', namespaces=_nsmap)
        if e1 is not None:
            logger.debug(f'    Splitting surface tensions in {p}')
            e2 = p.find('material2', namespaces=_nsmap)
            e = p.find('surfaceTension', namespaces=_nsmap)

            p.remove(e)
            p.remove(e1)
            p.remove(e2)

            if e1.text is not None:
                mids1 = e1.text.split()
                mids2 = e2.text.split()
                values = e.text.split()

                for i in range(len(values)):
                    e = etree.fromstring(f'<surfaceTension xmlns="https://foamflow.org">'
                                         f' <mid>{mids1[i]}</mid><mid>{mids2[i]}</mid><value>{values[i]}</value>'
                                         f'</surfaceTension>')
                    p.append(e)
    root.set('version', '4')


def _version_4(root: etree.Element, path):
    logger.debug('  Upgrading to v5')


    if (pp := root.find('numericalConditions', namespaces=_nsmap)) is not None:
        if (p := pp.find('discretizationSchemes', namespaces=_nsmap)) is not None:
            if p.find('pressure', namespaces=_nsmap) is None:
                logger.debug(f'    Adding "pressure" to {p}')
                e = etree.fromstring(
                    '<pressure xmlns="https://foamflow.org">momentumWeightedReconstruct</pressure>')
                p.append(e)

        if pp.find('densityBasedSolverParameters', namespaces=_nsmap) is None:
            logger.debug(f'    Adding "densityBasedSolverParameters" to {p}')
            e = etree.fromstring(
                '<densityBasedSolverParameters xmlns="https://foamflow.org">'
                '   <formulation>implicit</formulation>'
                '   <fluxType>roeFlux</fluxType>'
                '   <entropyFixCoefficient>0.5</entropyFixCoefficient>'
                '   <cutOffMachNumber>0.729</cutOffMachNumber>'
                '</densityBasedSolverParameters>')
            pp.insert(1, e)

    for e in root.findall('monitors/*/*/field/field[.="modifiedPressure"]', namespaces=_nsmap):
        logger.debug(f'    Replacing text of {e} to "pressure"')
        e.text = 'pressure'

    for p in root.findall('regions/region/boundaryConditions', namespaces=_nsmap):
        for e in p.findall('boundaryCondition/subsonicInflow', namespaces=_nsmap):
            e.tag = '{https://foamflow.org}subsonicInlet'

    if (p := root.find('numericalConditions/convergenceCriteria', namespaces=_nsmap)) is not None:
        if p.find('density', namespaces=_nsmap) is None:
            logger.debug(f'    Adding "density" to {p}')
            e = etree.fromstring(
                '<density xmlns="https://foamflow.org">'
                '   <absolute>0.001</absolute><relative>0.05</relative>'
                '</density>')
            p.insert(1, e)

    for p in root.findall('regions/region/boundaryConditions/boundaryCondition/farFieldRiemann', namespaces=_nsmap):
        if p.find('flowDirection/specificationMethod', namespaces=_nsmap) is None:
            logger.debug(f'    Updating "flowDirection" to {p}')
            e = p.find('flowDirection', namespaces=_nsmap)
            logger.debug(e)
            x = e.find('x', namespaces=_nsmap).text
            y = e.find('y', namespaces=_nsmap).text
            z = e.find('z', namespaces=_nsmap).text
            p.remove(e)

            e = etree.fromstring(
                '<flowDirection xmlns="https://foamflow.org">'
                '   <specificationMethod>direct</specificationMethod>'
                f'  <dragDirection><x>{x}</x><y>{y}</y><z>{z}</z></dragDirection>'
                '   <liftDirection><x>0</x><y>1</y><z>0</z></liftDirection>'
                '   <angleOfAttack>0</angleOfAttack><angleOfSideslip>0</angleOfSideslip>'
                '</flowDirection>')
            p.insert(0, e)

    for p in root.findall('monitors/forces/forceMonitor', namespaces=_nsmap):
        if p.find('forceDirection', namespaces=_nsmap) is None:
            logger.debug(f'    Changing directions to "forceDirection" in {p}')
            e = p.find('liftDirection', namespaces=_nsmap)
            liftX = e.find('x', namespaces=_nsmap).text
            liftY = e.find('y', namespaces=_nsmap).text
            liftZ = e.find('z', namespaces=_nsmap).text
            p.remove(e)

            e = p.find('dragDirection', namespaces=_nsmap)
            dragX = e.find('x', namespaces=_nsmap).text
            dragY = e.find('y', namespaces=_nsmap).text
            dragZ = e.find('z', namespaces=_nsmap).text
            p.remove(e)

            e = etree.fromstring(
                '<forceDirection xmlns="https://foamflow.org">'
                '   <specificationMethod>direct</specificationMethod>'
                f'  <dragDirection><x>{dragX}</x><y>{dragY}</y><z>{dragZ}</z></dragDirection>'
                f'  <liftDirection><x>{liftX}</x><y>{liftY}</y><z>{liftZ}</z></liftDirection>'
                '   <angleOfAttack>0</angleOfAttack><angleOfSideslip>0</angleOfSideslip>'
                '</forceDirection>')
            p.insert(3, e)
    root.set('version', '5')


def _version_5(root: etree.Element, path):
    logger.debug('  Upgrading to v6')


    for p in root.findall('models/turbulenceModels', namespaces=_nsmap):
        if p.find('des', namespaces=_nsmap) is None:
            logger.debug(f'    Adding "des" to {p}')
            e = etree.fromstring(
                '<des xmlns="https://foamflow.org">'
                '   <RANSModel>spalartAllmaras</RANSModel>'
                '   <spalartAllmarasOptions>'
                '       <lowReDamping>true</lowReDamping>'
                '   </spalartAllmarasOptions>'
                '   <DESOptions>'
                '       <delayedDES>false</delayedDES>'
                '   </DESOptions>'
                '   <modelConstants>'
                '       <DES>0.65</DES>'
                '       <DESKOmega>0.82</DESKOmega>'
                '       <DESKEpsilon>0.6</DESKEpsilon>'
                '   </modelConstants>'
                '   <shieldingFunctions>DDES</shieldingFunctions>'
                '   <lengthScaleModel>cubeRootVol</lengthScaleModel>'
                '</des>')
            p.insert(3, e)

    for p in root.findall('models/turbulenceModels', namespaces=_nsmap):
        if p.find('les', namespaces=_nsmap) is None:
            logger.debug(f'    Adding "les" to {p}')
            e = etree.fromstring(
                '<les xmlns="https://foamflow.org">'
                '   <subgridScaleModel>Smagorinsky</subgridScaleModel>'
                '   <lengthScaleModel>cubeRootVol</lengthScaleModel>'
                '   <modelConstants><k>0.094</k><e>1.048</e><w>0.325</w></modelConstants>'
                '</les>')
            p.insert(4, e)

    for p in root.findall('regions/region/boundaryConditions/boundaryCondition/turbulence', namespaces=_nsmap):
        if p.find('les', namespaces=_nsmap) is None:
            logger.debug(f'    Adding "les" to {p}')

            e = etree.fromstring(
                '<les xmlns="https://foamflow.org">'
                '   <specification>subgridScaleK</specification>'
                '   <subgridKineticEnergy>1</subgridKineticEnergy>'
                '   <subgridTurbulentIntensity>1</subgridTurbulentIntensity>'
                '   <turbulentViscosityRatio>10</turbulentViscosityRatio>'
                '</les>')
            p.append(e)

    for p in root.findall('monitors/points/pointMonitor', namespaces=_nsmap):
        if p.find('region', namespaces=_nsmap) is None:
            logger.debug(f'    Adding "region" to {p}')
            etree.SubElement(p, f'{{{_ns}}}region').text = ''

    if (p := root.find('models', namespaces=_nsmap)) is not None:
        if p.find('userDefinedScalars', namespaces=_nsmap) is None:
            logger.debug(f'    Adding "userDefinedScalars" to {p}')

            e = etree.fromstring(
                '<userDefinedScalars xmlns="https://foamflow.org">'
                '   <scalar scalarID="0">'
                '       <fieldName/>'
                '       <region/>'
                '       <material>0</material>'
                '       <diffusivity>'
                '           <specificationMethod/>'  # DF-22: the Add template starts unchosen
                '           <constant/>'
                '           <laminarAndTurbulentViscosity>'
                '               <laminarViscosityCoefficient/>'
                '               <turbulentViscosityCoefficient/>'
                '           </laminarAndTurbulentViscosity>'
                '       </diffusivity>'
                '   </scalar>'
                '</userDefinedScalars>')
            p.append(e)

    if (p := root.find('general/atmosphericBoundaryLayer', namespaces=_nsmap)) is not None:
        if p.find('userDefinedScalars', namespaces=_nsmap) is None:
            logger.debug(f'    Adding "userDefinedScalars" to {p}')

            e = etree.Element(f'{{{_ns}}}userDefinedScalars')
            p.append(e)

    for p in root.findall('regions/region/cellZones/cellZone/sourceTerms', namespaces=_nsmap):
        if p.find('userDefinedScalars', namespaces=_nsmap) is None:
            logger.debug(f'    Adding "userDefinedScalars" to {p}')

            e = etree.Element(f'{{{_ns}}}userDefinedScalars')
            p.append(e)

    for p in root.findall('regions/region/cellZones/cellZone/fixedValues', namespaces=_nsmap):
        if p.find('userDefinedScalars', namespaces=_nsmap) is None:
            logger.debug(f'    Adding "userDefinedScalars" to {p}')

            e = etree.Element(f'{{{_ns}}}userDefinedScalars')
            p.append(e)

    for p in root.findall('regions/region/boundaryConditions/boundaryCondition', namespaces=_nsmap):
        if p.find('userDefinedScalars', namespaces=_nsmap) is None:
            logger.debug(f'    Adding "userDefinedScalars" to {p}')

            e = etree.Element(f'{{{_ns}}}userDefinedScalars')
            p.append(e)

    for p in root.findall('regions/region/initialization/initialValues', namespaces=_nsmap):
        if p.find('userDefinedScalars', namespaces=_nsmap) is None:
            logger.debug(f'    Adding "userDefinedScalars" to {p}')

            e = etree.Element(f'{{{_ns}}}userDefinedScalars')
            p.append(e)

    for p in root.findall('regions/region/initialization/advanced/sections/section', namespaces=_nsmap):
        if p.find('userDefinedScalars', namespaces=_nsmap) is None:
            logger.debug(f'    Adding "userDefinedScalars" to {p}')

            e = etree.Element(f'{{{_ns}}}userDefinedScalars')
            p.insert(10, e)

    if (p := root.find('numericalConditions/discretizationSchemes', namespaces=_nsmap)) is not None:
        if p.find('scalar', namespaces=_nsmap) is None:
            logger.debug(f'    Adding "scalar" to {p}')

            e = etree.Element(f'{{{_ns}}}scalar')
            e.text = 'secondOrderUpwind'
            p.append(e)

    if (p := root.find('numericalConditions/underRelaxationFactors', namespaces=_nsmap)) is not None:
        if p.find('scalar', namespaces=_nsmap) is None:
            logger.debug(f'    Adding "scalar, scalarFinal" to {p}')

            e = etree.Element(f'{{{_ns}}}scalar')
            e.text = '0.7'
            p.append(e)

            e = etree.Element(f'{{{_ns}}}scalarFinal')
            e.text = '1'
            p.append(e)

    if (p := root.find('numericalConditions/convergenceCriteria', namespaces=_nsmap)) is not None:
        if p.find('scalar', namespaces=_nsmap) is None:
            logger.debug(f'    Adding "scalar" to {p}')

            e = etree.fromstring(
                '<scalar xmlns="https://foamflow.org">'
                '   <absolute>0.001</absolute><relative>0.05</relative>'
                '</scalar>')
            p.append(e)

    for e in root.findall('monitors/*/*/field/mid', namespaces=_nsmap):
        e.tag = f'{{{_ns}}}fieldID'

    if (p := root.find('numericalConditions/advanced/limits', namespaces=_nsmap)) is not None:
        if p.find('maximumViscosityRatio', namespaces=_nsmap) is None:
            logger.debug(f'    Adding "maximumViscosityRatio" to {p}')

            e = etree.Element(f'{{{_ns}}}maximumViscosityRatio')
            e.text = '1e5'
            p.append(e)

    for p in root.findall('regions/region/boundaryConditions/boundaryCondition/pressureOutlet', namespaces=_nsmap):
        if p.find('nonReflective', namespaces=_nsmap) is None:
            logger.debug(f'    nonReflective option to {p}')

            e = etree.Element(f'{{{_ns}}}nonReflective')
            e.text = 'false'
            p.insert(1, e)
    root.set('version', '6')


def _version_6(root: etree.Element, path):
    logger.debug('  Upgrading to v7')

    if (p := root.find('numericalConditions/advanced', namespaces=_nsmap)) is not None:
        if p.find('equations', namespaces=_nsmap) is None:
            logger.debug(f'    Adding "equations" to {p}')

            includeEnergyTerms = ('true'
                                  if root.find('general/solverType', namespaces=_nsmap).text == 'densityBased'
                                  else 'false')

            e = etree.fromstring(
                '<equations xmlns="https://foamflow.org">'
                '   <flow>true</flow>'
                '   <energy disabled="false">'
                f'      <includeViscousDissipationTerms>{includeEnergyTerms}</includeViscousDissipationTerms>'
                f'      <includeKineticEnergyTerms>{includeEnergyTerms}</includeKineticEnergyTerms>'
                f'      <includePressureWorkTerms>{includeEnergyTerms}</includePressureWorkTerms>'
                '   </energy>'
                '   <UDS>true</UDS>'
                '</equations>')
            p.append(e)

    df = pd.read_csv(resource.file(MATERIALS_PATH), header=0, index_col=0).transpose()
    materialDB = df.where(pd.notnull(df), None).fillna(1).to_dict()

    air = materialDB['aluminum']
    for p in root.findall('materials/material', namespaces=_nsmap):
        name = p.find('name', namespaces=_nsmap).text
        properties = materialDB.get(name, air)

        if p.find('type', namespaces=_nsmap) is None:
            logger.debug(f'    Adding "type" to {p}')

            e = etree.Element(f'{{{_ns}}}type')
            e.text = 'nonmixture'
            p.insert(1, e)

        if p.find('phase', namespaces=_nsmap).text == 'gas':
            if (density := p.find('density', namespaces=_nsmap)) is not None:
                if density.find('pengRobinsonParameters', namespaces=_nsmap) is None:
                    logger.debug(f'    Adding "pengRobinsonParameters" to {p}')

                    e = etree.fromstring('<pengRobinsonParameters xmlns="https://foamflow.org">'
                                         f' <criticalTemperature>{properties["criticalTemperature"]}</criticalTemperature>'
                                         f' <criticalPressure>{properties["criticalPressure"]}</criticalPressure>'
                                         f' <criticalSpecificVolume>'
                                         f'     {round(1 / float(properties["criticalDensity"]), 4)}'
                                         f' </criticalSpecificVolume>'
                                         f' <acentricFactor>{properties["acentricFactor"]}</acentricFactor>'
                                         '</pengRobinsonParameters>')
                    density.append(e)

    if (p := root.find('models/turbulenceModels', namespaces=_nsmap)) is not None:
        if p.find('turbulentSchmidtNumber', namespaces=_nsmap) is None:
            logger.debug(f'    Adding "turbulentSchmidtNumber" to {p}')

            e = etree.Element(f'{{{_ns}}}turbulentSchmidtNumber')
            e.text = '0.7'
            p.append(e)

    for p in root.findall('regions/region/cellZones/cellZone/fixedValues', namespaces=_nsmap):
        if p.find('species', namespaces=_nsmap) is None:
            logger.debug(f'    Adding "species" to {p}')

            e = etree.Element(f'{{{_ns}}}species')
            p.append(e)

    for p in root.findall('regions/region/boundaryConditions/boundaryCondition', namespaces=_nsmap):
        if p.find('species', namespaces=_nsmap) is None:
            logger.debug(f'    Adding "species" to {p}')

            e = etree.Element(f'{{{_ns}}}species')
            p.append(e)

    for p in root.findall('regions/region/initialization/initialValues', namespaces=_nsmap):
        if p.find('species', namespaces=_nsmap) is None:
            logger.debug(f'    Adding "species" to {p}')

            e = etree.Element(f'{{{_ns}}}species')
            p.append(e)

    for p in root.findall('regions/region/initialization/advanced/sections/section', namespaces=_nsmap):
        if p.find('species', namespaces=_nsmap) is None:
            logger.debug(f'    Adding "species" to {p}')

            e = etree.Element(f'{{{_ns}}}species')
            p.insert(11, e)

    if (p := root.find('numericalConditions/discretizationSchemes', namespaces=_nsmap)) is not None:
        if p.find('species', namespaces=_nsmap) is None:
            logger.debug(f'    Adding "species" to {p}')

            e = etree.Element(f'{{{_ns}}}species')
            e.text = 'firstOrderUpwind'
            p.append(e)

    if (p := root.find('numericalConditions/underRelaxationFactors', namespaces=_nsmap)) is not None:
        if p.find('species', namespaces=_nsmap) is None:
            logger.debug(f'    Adding "species, speciesFinal" to {p}')

            e = etree.Element(f'{{{_ns}}}species')
            e.text = '0.3'
            p.append(e)

            e = etree.Element(f'{{{_ns}}}speciesFinal')
            e.text = '1'
            p.append(e)

    if (p := root.find('numericalConditions/convergenceCriteria', namespaces=_nsmap)) is not None:
        if p.find('species', namespaces=_nsmap) is None:
            logger.debug(f'    Adding "species" to {p}')

            e = etree.fromstring(
                '<species xmlns="https://foamflow.org">'
                '   <absolute>0.001</absolute><relative>0.05</relative>'
                '</species>')
            p.append(e)

    if (p := root.find('numericalConditions/advanced/equations', namespaces=_nsmap)) is not None:
        if p.find('species', namespaces=_nsmap) is None:
            logger.debug(f'    Adding "species" to {p}')

            e = etree.Element(f'{{{_ns}}}species')
            e.text = 'true'
            p.append(e)
    root.set('version', '7')


def _version_7(root: etree.Element, path):
    logger.debug('  Upgrading to v8')


    if (p := root.find('general/atmosphericBoundaryLayer', namespaces=_nsmap)) is not None:
        if (e := p.find('userDefinedScalars', namespaces=_nsmap)) is not None:
            logger.debug(f'    Removing "userDefinedScalars" from {p}')
            p.remove(e)

    for p in root.findall('materials/material/viscosity', namespaces=_nsmap):
        if p.find('../phase', namespaces=_nsmap).text == 'liquid':
            if p.find('cross', namespaces=_nsmap) is None:
                logger.debug(f'    Adding "cross" to {p}')

                e = etree.fromstring(
                    '<cross xmlns="https://foamflow.org">'
                    '   <zeroShearViscosity>1e-01</zeroShearViscosity>'
                    '   <infiniteShearViscosity>1.5e-05</infiniteShearViscosity>'
                    '   <naturalTime>1</naturalTime>'
                    '   <powerLawIndex>0.5</powerLawIndex>'
                    '</cross>')
                p.append(e)

            if p.find('herschelBulkley', namespaces=_nsmap) is None:
                logger.debug(f'    Adding "herschelBulkley" to {p}')

                e = etree.fromstring(
                    '<herschelBulkley xmlns="https://foamflow.org">'
                    '   <zeroShearViscosity>1.5e-04</zeroShearViscosity>'
                    '   <yieldStressThreshold>1.75e-05</yieldStressThreshold>'
                    '   <consistencyIndex>8.9721e-3</consistencyIndex>'
                    '   <powerLawIndex>0.8601</powerLawIndex>'
                    '</herschelBulkley>')
                p.append(e)

            if p.find('carreau', namespaces=_nsmap) is None:
                logger.debug(f'    Adding "carreau" to {p}')

                e = etree.fromstring(
                    '<carreau xmlns="https://foamflow.org">'
                    '   <zeroShearViscosity></zeroShearViscosity>'
                    '   <infiniteShearViscosity></infiniteShearViscosity>'
                    '   <relaxationTime></relaxationTime>'
                    '   <powerLawIndex></powerLawIndex>'
                    '   <linearityDeviation>2</linearityDeviation>'
                    '</carreau>')
                p.append(e)

            if p.find('nonNewtonianPowerLaw', namespaces=_nsmap) is None:
                logger.debug(f'    Adding "nonNewtonianPowerLaw" to {p}')

                e = etree.fromstring(
                    '<nonNewtonianPowerLaw xmlns="https://foamflow.org">'
                    '   <maximumViscosity>1e-03</maximumViscosity>'
                    '   <minimumViscosity>1e-06</minimumViscosity>'
                    '   <consistencyIndex>8.42</consistencyIndex>'
                    '   <powerLawIndex>0.61</powerLawIndex>'
                    '</nonNewtonianPowerLaw>')
                p.append(e)

    for p in root.findall('models/userDefinedScalars/scalar', namespaces=_nsmap):
        e = p.find('diffusivity/specificationMethod', namespaces=_nsmap)
        if e.text == 'turbulentViscosity':
            logger.debug(f'    Updating "diffusivity" of {p}')

            e.text = 'laminarAndTurbulentViscosity'
            p.find('diffusivity/laminarAndTurbulentViscosity/laminarViscosityCoefficient', namespaces=_nsmap).text = '0'
            p.find('diffusivity/laminarAndTurbulentViscosity/turbulentViscosityCoefficient', namespaces=_nsmap).text = '1'

    for p in root.findall('regions/region/phaseInteractions', namespaces=_nsmap):
        if p.find('massTransfers', namespaces=_nsmap) is None:
            logger.debug(f'    Adding "massTransfers" to {p}')
            e = etree.fromstring('<massTransfers xmlns="https://foamflow.org">'
                                 '  <massTransfer>'
                                 '      <from>0</from>'
                                 '      <to>0</to>'
                                 '      <mechanism>cavitation</mechanism>'
                                 '      <cavitation>'
                                 '          <model>none</model>'
                                 '          <vaporizationPressure>2300</vaporizationPressure>'
                                 '          <schnerrSauer>'
                                 '              <evaporationCoefficient>1</evaporationCoefficient>'
                                 '              <condensationCoefficient>1</condensationCoefficient>'
                                 '              <bubbleDiameter>2.0e-06</bubbleDiameter>'
                                 '              <bubbleNumberDensity>1.6e+13</bubbleNumberDensity>'
                                 '          </schnerrSauer>'
                                 '          <kunz>'
                                 '              <evaporationCoefficient>1000</evaporationCoefficient>'
                                 '              <condensationCoefficient>1000</condensationCoefficient>'
                                 '              <meanFlowTimeScale>0.005</meanFlowTimeScale>'
                                 '              <freeStreamVelocity>20.0</freeStreamVelocity>'
                                 '          </kunz>'
                                 '          <merkle>'
                                 '              <evaporationCoefficient>1e-3</evaporationCoefficient>'
                                 '              <condensationCoefficient>80</condensationCoefficient>'
                                 '              <meanFlowTimeScale>0.005</meanFlowTimeScale>'
                                 '              <freeStreamVelocity>20.0</freeStreamVelocity>'
                                 '          </merkle>'
                                 '          <zwartGerberBelamri>'
                                 '              <evaporationCoefficient>1</evaporationCoefficient>'
                                 '              <condensationCoefficient>1</condensationCoefficient>'
                                 '              <bubbleDiameter>2e-6</bubbleDiameter>'
                                 '              <nucleationSiteVolumeFraction>1e-3</nucleationSiteVolumeFraction>'
                                 '          </zwartGerberBelamri>'
                                 '      </cavitation>'
                                 '  </massTransfer>'
                                 '</massTransfers>')
            p.append(e)

    for p in root.findall('regions/region/boundaryConditions/boundaryCondition/wall/temperature', namespaces=_nsmap):
        if p.find('wallLayers', namespaces=_nsmap) is None:
            logger.debug(f'    Adding "wallLayers" to {p}')
            e = etree.fromstring('<wallLayers disabled="true" xmlns="https://foamflow.org">'
                                 '  <thicknessLayers></thicknessLayers>'
                                 '  <thermalConductivityLayers></thermalConductivityLayers>'
                                 '</wallLayers>')
            p.append(e)

    for p in root.findall('runCalculation/runConditions', namespaces=_nsmap):
        if p.find('maxDiffusionNumber', namespaces=_nsmap) is None:
            logger.debug(f'    Adding "maxDiffusionNumber" to {p}')
            e = etree.Element(f'{{{_ns}}}maxDiffusionNumber')
            e.text = '10'
            p.insert(5, e)
    root.set('version', '8')


def _version_8(root: etree.Element, path):
    logger.debug('  Upgrading to v9')


    for p in root.findall('regions/region/boundaryConditions/boundaryCondition/freeStream', namespaces=_nsmap):
        speed = '1'
        if p.find('flowDirection', namespaces=_nsmap) is None:
            logger.debug(f'    Adding "flowDirection" to {p}')

            x, y, z = 1, 0, 0
            if (e := p.find('streamVelocity', namespaces=_nsmap)) is not None:
                x = e.find('x', namespaces=_nsmap).text
                y = e.find('y', namespaces=_nsmap).text
                z = e.find('z', namespaces=_nsmap).text

                p.remove(e)

                if s := sqrt(float(x) ** 2 + float(y) ** 2 + float(z) ** 2):
                    speed = '{:.6g}'.format(s)

            e = etree.fromstring('<flowDirection xmlns="https://foamflow.org">'
                                 '  <specificationMethod>direct</specificationMethod>'
                                 f' <flowDirection><x>{x}</x><y>{y}</y><z>{z}</z></flowDirection>'
                                 '  <dragDirection><x>1</x><y>0</y><z>0</z></dragDirection>'
                                 '  <liftDirection><x>0</x><y>1</y><z>0</z></liftDirection>'
                                 '  <angleOfAttack>0</angleOfAttack>'
                                 '  <angleOfSideslip>0</angleOfSideslip>'
                                 '</flowDirection>')
            p.insert(0, e)

        if p.find('speed', namespaces=_nsmap) is None:
            logger.debug(f'    Adding "speed" to {p}')

            child = etree.Element(f'{{{_ns}}}speed')
            child.text = speed
            p.insert(1, child)

    for p in root.findall('regions/region/boundaryConditions/boundaryCondition/farFieldRiemann/flowDirection', namespaces=_nsmap):
        if p.find('flowDirection', namespaces=_nsmap) is None:
            logger.debug(f'    Adding "flowDirection" to {p}')

            x, y, z = 1, 0, 0
            if (e := p.find('dragDirection', namespaces=_nsmap)) is not None:
                x = e.find('x', namespaces=_nsmap).text
                y = e.find('y', namespaces=_nsmap).text
                z = e.find('z', namespaces=_nsmap).text

            e = etree.fromstring(
                f'<flowDirection xmlns="https://foamflow.org"><x>{x}</x><y>{y}</y><z>{z}</z></flowDirection>')
            p.insert(1, e)

    if (p := root.find('numericalConditions/advanced', namespaces=_nsmap)) is not None:
        if p.find('collateralFields', namespaces=_nsmap) is None:
            logger.debug(f'    Adding "collateralFields" to {p}')

            e = etree.fromstring('<collateralFields xmlns="https://foamflow.org">'
                                 '  <age>false</age>'
                                 '  <heatTransferCoefficient>false</heatTransferCoefficient>'
                                 '  <machNumber>false</machNumber>'
                                 '  <q>false</q>'
                                 '  <totalPressure>false</totalPressure>'
                                 '  <vorticity>false</vorticity>'
                                 '  <wallHeatFlux>false</wallHeatFlux>'
                                 '  <wallShearStress>false</wallShearStress>'
                                 '  <wallYPlus>false</wallYPlus>'
                                 '</collateralFields>')
            p.append(e)
    root.set('version', '9')


def _version_9(root: etree.Element, path):
    logger.debug('  Upgrading to v10')


    for p in root.findall('regions/region/boundaryConditions/boundaryCondition/wall/velocity', namespaces=_nsmap):
        if p.find('wallMotion', namespaces=_nsmap) is None:
            logger.debug(f'    Adding "wallMotion" to {p}')

            e = p.find('type', namespaces=_nsmap)
            type_ = e.text

            wallMotion = 'stationaryWall'
            atmospheric = 'false'
            movingMotion = 'translationalMotion'
            shearCondition = 'noSlip'
            if type_ == 'slip':
                shearCondition = 'slip'
            elif type_ == 'atmosphericWall':
                atmospheric = 'true'
            elif type_ != 'noSlip':
                wallMotion = 'movingWall'

                if type_ == 'movingWall':
                    movingMotion = 'meshMotion'
                elif type_ == 'translationalMovingWall':
                    movingMotion = 'translationalMotion'
                elif type_ == 'rotationalMovingWall':
                    movingMotion = 'rotationalMotion'

            p.remove(e)

            e = etree.fromstring('<wallMotion xmlns="https://foamflow.org">'
                                 f' <type>{wallMotion}</type>'
                                 f' <stationaryWall><atmosphericWall>{atmospheric}</atmosphericWall></stationaryWall>'
                                 f' <movingWall><motion>{movingMotion}</motion></movingWall>'
                                 '</wallMotion>')
            p.insert(0, e)

            e = etree.fromstring(
                f'<shearCondition xmlns="https://foamflow.org">{shearCondition}</shearCondition>')
            p.insert(1, e)

            e = etree.fromstring('<wallRoughness xmlns="https://foamflow.org">'
                                 '  <height>0</height><constant>0.5</constant>'
                                 '</wallRoughness>')
            p.insert(2, e)

    for p in root.findall('regions/region/boundaryConditions/boundaryCondition/wall/temperature', namespaces=_nsmap):
        if p.find('externalEmissivity', namespaces=_nsmap) is None:
            logger.debug(f'    Adding "externalEmissivity" to {p}')

            e = etree.Element(f'{{{_ns}}}externalEmissivity')
            e.text = '0'
            p.insert(5, e)

    if root.find('scaffolds', namespaces=_nsmap) is None:
        index = root.index(root.find('monitors', namespaces=_nsmap))
        p = etree.Element(f'{{{_ns}}}scaffolds')
        root.insert(index + 1, p)

        e = etree.Element(f'{{{_ns}}}boundaries')
        p.append(e)
        e = etree.Element(f'{{{_ns}}}diskScaffolds')
        p.append(e)
        e = etree.Element(f'{{{_ns}}}isoSurfaces')
        p.append(e)
        e = etree.Element(f'{{{_ns}}}lineScaffolds')
        p.append(e)
        e = etree.Element(f'{{{_ns}}}parallelograms')
        p.append(e)
        e = etree.Element(f'{{{_ns}}}planeScaffolds')
        p.append(e)
        e = etree.Element(f'{{{_ns}}}sphereScaffolds')
        p.append(e)

    if root.find('graphics', namespaces=_nsmap) is None:
        index = root.index(root.find('scaffolds', namespaces=_nsmap))
        p = etree.Element(f'{{{_ns}}}graphics')
        root.insert(index + 1, p)

    if (p := root.find('numericalConditions', namespaces=_nsmap)) is not None:
        if p.find('numberOfNonOrthogonalCorrectors', namespaces=_nsmap) is None:
            logger.debug(f'    Adding "numberOfNonOrthogonalCorrectors" to {p}')

            e = etree.Element(f'{{{_ns}}}numberOfNonOrthogonalCorrectors')
            e.text = '0'
            p.insert(8, e)
    root.set('version', '10')


def _version_10(root: etree.Element, path):
    logger.debug('  Upgrading to v11')


    for p in root.findall('materials/material/specificHeat', namespaces=_nsmap):
        if (e := p.find('piecewisePolynomial', namespaces=_nsmap)) is not None:  # it was a temporary name, which has changed to "janaf"
            p.remove(e)

        if p.find('janaf', namespaces=_nsmap) is None:
            logger.debug(f'    Adding "janaf" to {p}')

            e = etree.fromstring('<janaf xmlns="https://foamflow.org">'
                                 ' <lowTemperature>200</lowTemperature>'
                                 ' <commonTemperature>1000</commonTemperature>'
                                 ' <highTemperature>6000</highTemperature>'
                                 ' <lowCoefficients>0 0 0 0 0 0 0</lowCoefficients>'
                                 ' <highCoefficients>0 0 0 0 0 0 0</highCoefficients>'
                                 '</janaf>')
            p.append(e)

    for p in root.findall('materials/material', namespaces=_nsmap):
        phase = p.find('phase', namespaces=_nsmap).text
        density = p.find('density', namespaces=_nsmap)

        if phase == 'gas' and density.find('boussinesq', namespaces=_nsmap) is None:
            logger.debug(f'    Adding "boussinesq" to {p}')

            e = etree.fromstring('<boussinesq xmlns="https://foamflow.org">'
                                 ' <rho0>1</rho0>'
                                 ' <T0>300</T0>'
                                 ' <beta>3e-03</beta>'
                                 '</boussinesq>')
            density.append(e)

        if phase == 'liquid' and density.find('perfectFluid', namespaces=_nsmap) is None:
            logger.debug(f'    Adding "perfectFluid" to {p}')

            e = etree.fromstring('<perfectFluid xmlns="https://foamflow.org">'
                                 ' <rho0>998</rho0>'
                                 ' <T>288</T>'
                                 ' <beta>4.609e-10</beta>'
                                 '</perfectFluid>')
            density.append(e)

    for p in root.findall('regions/region/boundaryConditions/boundaryCondition', namespaces=_nsmap):
        if p.find('pressure', namespaces=_nsmap) is None:
            logger.debug(f'    Adding "pressure" to {p}')

            e = etree.Element(f'{{{_ns}}}pressure')
            e.text = '0'
            p.append(e)

        if p.find('fanCurveName', namespaces=_nsmap) is None:
            logger.debug(f'    Adding "fanCurveName" to {p}')

            e = etree.Element(f'{{{_ns}}}fanCurveName')
            e.text = str(UUID(int = 0))
            p.append(e)

        if p.find('thermoCoupledWall', namespaces=_nsmap) is None:
            logger.debug(f'    Adding "thermoCoupledWall" to {p}')
            e = etree.fromstring('''
                <thermoCoupledWall xmlns="https://foamflow.org">
                    <temperature>
                        <wallLayers disabled="true">
                            <thicknessLayers></thicknessLayers>
                            <thermalConductivityLayers></thermalConductivityLayers>
                        </wallLayers>
                    </temperature>
                </thermoCoupledWall>
            ''')
            p.insert(17, e)

        if p.find('flowRateOutlet', namespaces=_nsmap) is None:
            logger.debug(f'    Adding "flowRateOutlet" to {p}')
            e = etree.fromstring('''
                <flowRateOutlet xmlns="https://foamflow.org">
                    <flowRate>
                        <specification>massFlowRate</specification>
                        <volumeFlowRate>1</volumeFlowRate>
                        <massFlowRate>1</massFlowRate>
                    </flowRate>
                </flowRateOutlet>
            ''')
            p.insert(7, e)

        if (e := p.find('fan', namespaces=_nsmap)) is not None:
            p.remove(e)

            type_ = p.find('physicalType', namespaces=_nsmap)
            if type_.text == 'fan':
                type_.text = 'cyclic'
    root.set('version', '11')


def _version_11(root: etree.Element, path):
    logger.debug('  Upgrading to v12')


    if (p := root.find('general/atmosphericBoundaryLayer', namespaces=_nsmap)) is not None:
        e = p.find('flowDirection', namespaces=_nsmap)
        if e.find('specMethod', namespaces=_nsmap) is None:
            logger.debug(f'    Adding "specMethod" to {e}')

            x = e.find('x', namespaces=_nsmap).text
            y = e.find('y', namespaces=_nsmap).text
            z = e.find('z', namespaces=_nsmap).text

            p.remove(e)

            e = etree.fromstring(f'''
                <flowDirection xmlns="https://foamflow.org">
                    <specMethod>direct</specMethod>
                    <value>
                        <x>{x}</x>
                        <y>{y}</y>
                        <z>{z}</z>
                    </value>
                </flowDirection>
            ''')

            p.insert(0, e)

        if p.find('pasquillStability', namespaces=_nsmap) is None:
            e = etree.fromstring('''
                <pasquillStability xmlns="https://foamflow.org" disabled="true">
                    <stabilityClass>D</stabilityClass>
                    <latitude>37</latitude>
                    <surfaceHeatFlux>0</surfaceHeatFlux>
                    <referenceDensity>1.225</referenceDensity>
                    <referenceSpecificHeat>1006.0</referenceSpecificHeat>
                    <referenceTemperature>298.15</referenceTemperature>
                </pasquillStability>
            ''')

            p.append(e)

    for e in root.findall('monitors/*/*/field', namespaces=_nsmap):
        logger.debug(f'    Replacing text of {e} to "fieldCategory", "fieldCodeName' and "fieldComponent")

        p = e.getparent()
        fieldCategory = 'basic'
        fieldCodeName = e.find('field', namespaces=_nsmap).text
        fieldID = e.find('fieldID', namespaces=_nsmap).text
        fieldComponent = '1'

        if fieldCodeName == 'speed':
            fieldCodeName = 'Velocity'
        elif fieldCodeName == 'xVelocity':
            fieldCodeName = 'Velocity'
            fieldComponent = '2'
        elif fieldCodeName == 'yVelocity':
            fieldCodeName = 'Velocity'
            fieldComponent = '4'
        elif fieldCodeName == 'zVelocity':
            fieldCodeName = 'Velocity'
            fieldComponent = '8'
        elif fieldCodeName == 'material':
            if any((m.text or 'off') != 'off' for m in root.findall('regions/region/multiphase/model', namespaces=_nsmap)):  # MRMP
                fieldCategory = 'phase'
                fieldCodeName = fieldID
            elif root.find('models/speciesModels', namespaces=_nsmap).text == 'on':
                fieldCategory = 'specie'
                fieldCodeName = fieldID
        elif fieldCodeName == 'scalar':
            fieldCategory = 'userScalar'
            fieldCodeName = fieldID

        categoryElement = etree.Element(f'{{{_ns}}}fieldCategory')
        categoryElement.text = fieldCategory

        codeNameElement = etree.Element(f'{{{_ns}}}fieldCodeName')
        codeNameElement.text = fieldCodeName

        componentElement = etree.Element(f'{{{_ns}}}fieldComponent')
        componentElement.text = fieldComponent

        p.remove(e)

        index = 3 if p.find('reportType', namespaces=_nsmap) is None else 4

        for child in [categoryElement, codeNameElement, componentElement]:
            p.insert(index, child)
            index += 1

    if (p := root.find('models', namespaces=_nsmap)) is not None:
        if p.find('DPMModels', namespaces=_nsmap) is None:
            logger.debug(f'    Adding "DPMModels" to {p}')

            e = etree.fromstring('''
                <DPMModels xmlns="https://foamflow.org">
                    <properties>
                        <particleType>none</particleType>
                        <inert>
                            <inertParticle>0</inertParticle>
                        </inert>
                        <droplet>
                            <composition/>
                            <temperature>300</temperature>
                        </droplet>
                        <numericalConditions>
                            <interactionWithContinuousPhase>true</interactionWithContinuousPhase>
                            <maxParticleCourantNumber>0.3</maxParticleCourantNumber>
                            <DPMIterationInterval>10</DPMIterationInterval>
                            <nodeBasedAveraging>true</nodeBasedAveraging>
                            <trackingScheme>implicit</trackingScheme>
                        </numericalConditions>
                        <kinematicModel>
                            <dragForce>
                                <specification>sphereDrag</specification>
                                <nonSphereDrag>
                                    <shapeFactor>0.9</shapeFactor>
                                </nonSphereDrag>
                                <TomiyamaDrag>
                                    <surfaceTension>0.9</surfaceTension>
                                    <contamination>pure</contamination>
                                </TomiyamaDrag>
                            </dragForce>
                            <liftForce>
                                <specification>none</specification>
                                <TomiyamaLift>
                                    <surfaceTension>0.9</surfaceTension>
                                </TomiyamaLift>
                            </liftForce>
                            <gravity>false</gravity>
                            <pressureGradient>false</pressureGradient>
                            <brownianMotionForce disabled="true">
                                <molecularFreePathLength>0.9</molecularFreePathLength>
                                <useTurbulence>false</useTurbulence>
                            </brownianMotionForce>
                        </kinematicModel>
                        <turbulentDispersion>none</turbulentDispersion>
                        <heatTransfer>
                            <specification>none</specification>
                            <ranzMarshall>
                                <birdCorrection>true</birdCorrection>
                            </ranzMarshall>
                        </heatTransfer>
                        <evaporation>
                            <model>none</model>
                            <enthalpyTransferType>enthalpyDifference</enthalpyTransferType>
                        </evaporation>
                    </properties>
                    <injections/>
                </DPMModels>
            ''')
            p.append(e)

    for p in root.findall('regions/region/boundaryConditions/boundaryCondition', namespaces=_nsmap):
        if p.find('patchInteraction', namespaces=_nsmap) is None:
            logger.debug(f'    Updating "patchInteraction" to {p}')

            e = etree.fromstring(f'''
                <patchInteraction xmlns="{_ns}">
                    <type>reflect</type>
                    <reflect>
                        <coefficientOfRestitution>
                            <normal>1</normal>
                            <tangential>1</tangential>
                        </coefficientOfRestitution>
                    </reflect>
                    <recycle>
                        <recycleBoundary>0</recycleBoundary>
                        <recycleFraction>1</recycleFraction>
                    </recycle>
                </patchInteraction>
            ''')
            p.append(e)

    for materialNode in root.findall('materials/material', namespaces=_nsmap):
        chemicalFormulaNode = materialNode.find('chemicalFormula', namespaces=_nsmap)
        if chemicalFormulaNode is None:
            name = materialNode.find('name', namespaces=_nsmap).text
            materialNode.insert(2, etree.fromstring(f'<chemicalFormula xmlns="{_ns}">{name}</chemicalFormula>'))

        # Values for water
        criticalPressure= '22100000.0'
        criticalTemperature = '647.096'
        criticalSpecificVolume = '0.00317'
        acentricFactor = '0.344292'
        densityNode = materialNode.find('density', namespaces=_nsmap)
        if densityNode is not None:
            pengRobinsonNode = densityNode.find('pengRobinsonParameters', namespaces=_nsmap)
            if pengRobinsonNode is not None:
                criticalTemperatureNode = pengRobinsonNode.find('criticalTemperature', namespaces=_nsmap)
                if criticalTemperatureNode is not None:
                    criticalTemperature = criticalTemperatureNode.text

                criticalPressureNode = pengRobinsonNode.find('criticalPressure', namespaces=_nsmap)
                if criticalPressureNode is not None:
                    criticalPressure = criticalPressureNode.text

                criticalSpecificVolumeNode = pengRobinsonNode.find('criticalSpecificVolume', namespaces=_nsmap)
                if criticalSpecificVolumeNode is not None:
                    criticalSpecificVolume = criticalSpecificVolumeNode.text

                acentricFactorNode = pengRobinsonNode.find('acentricFactor', namespaces=_nsmap)
                if acentricFactorNode is not None:
                    acentricFactor = acentricFactorNode.text

                densityNode.remove(pengRobinsonNode)

        if materialNode.find('transport', namespaces=_nsmap) is None:
            conductivityNode = materialNode.find('thermalConductivity', namespaces=_nsmap)
            conductivitySpecNode = conductivityNode.find('specification', namespaces=_nsmap)
            conductivityConstantNode = conductivityNode.find('constant', namespaces=_nsmap)
            conductivityPolynomialNode = conductivityNode.find('polynomial', namespaces=_nsmap)
            materialNode.remove(conductivityNode)

            viscosityNode = materialNode.find('viscosity', namespaces=_nsmap)
            if viscosityNode is None:  # Solid
                materialNode.insert(6, etree.fromstring(
                    f'<transport xmlns="{_ns}">'
                    f'   <specification>{conductivitySpecNode.text}</specification>'
                    '    <viscosity>1</viscosity>'
                    f'   <thermalConductivity>{conductivityConstantNode.text}</thermalConductivity>'
                    '    <polynomial>'
                    '        <viscosity>0</viscosity>'
                    f'       <thermalConductivity>{conductivityPolynomialNode.text or "0"}</thermalConductivity>'
                    '    </polynomial>'
                    '</transport>'
                ))
            else:
                viscosityNode.tag = f'{{{_ns}}}transport'
                viscosityConstantNode = viscosityNode.find('constant', namespaces=_nsmap)
                viscosityPolynomicalNode = viscosityNode.find('polynomial', namespaces=_nsmap)
                viscosityConstantNode.tag = f'{{{_ns}}}viscosity'
                viscosityNode.remove(viscosityPolynomicalNode)
                viscosityNode.insert(2, etree.fromstring(f'<thermalConductivity xmlns="{_ns}">{conductivityConstantNode.text}</thermalConductivity>'))
                viscosityNode.insert(3, etree.fromstring(
                    f'<polynomial xmlns="{_ns}">'
                    f'    <viscosity>{viscosityPolynomicalNode.text or "0"}</viscosity>'
                    f'   <thermalConductivity>{conductivityPolynomialNode.text or "0"}</thermalConductivity>'
                    '</polynomial>'
                ))

                saturationPressureNode = materialNode.find('saturationPressure', namespaces=_nsmap)
                if saturationPressureNode is not None:
                    materialNode.remove(saturationPressureNode)

                materialNode.append(etree.fromstring(f'<criticalTemperature xmlns="{_ns}">{criticalTemperature}</criticalTemperature>'))
                materialNode.append(etree.fromstring(f'<criticalPressure xmlns="{_ns}">{criticalPressure}</criticalPressure>'))
                materialNode.append(etree.fromstring(f'<criticalSpecificVolume xmlns="{_ns}">{criticalSpecificVolume}</criticalSpecificVolume>'))
                materialNode.append(etree.fromstring(f'<tripleTemperature xmlns="{_ns}">273.16</tripleTemperature>'))
                materialNode.append(etree.fromstring(f'<triplePressure xmlns="{_ns}">611.657</triplePressure>'))
                materialNode.append(etree.fromstring(f'<normalBoilingTemperature xmlns="{_ns}">373.15</normalBoilingTemperature>'))
                materialNode.append(etree.fromstring(f'<standardStateEnthalpy xmlns="{_ns}">0</standardStateEnthalpy>'))
                materialNode.append(etree.fromstring(f'<referenceTemperature xmlns="{_ns}">298.15</referenceTemperature>'))
                materialNode.append(etree.fromstring(f'<acentricFactor xmlns="{_ns}">{acentricFactor}</acentricFactor>'))
                materialNode.append(etree.fromstring(f'<saturationPressure xmlns="{_ns}"><type>constant</type><constant>3169</constant></saturationPressure>'))
                materialNode.append(etree.fromstring(f'<enthalpyOfVaporization xmlns="{_ns}"><type>constant</type><constant>2442000</constant></enthalpyOfVaporization>'))
                materialNode.append(etree.fromstring(f'<dropletSurfaceTension xmlns="{_ns}"><type>constant</type><constant>0.0</constant></dropletSurfaceTension>'))
    root.set('version', '12')


def _version_12(root: etree.Element, path):
    logger.debug('  Upgrading to v13')


    if (solver_type_el := root.find('general/solverType', namespaces=_nsmap)) is not None:
        if solver_type_el.text == 'densityBased':
            logger.debug('    Changing solverType from densityBased to pressureBased')
            solver_type_el.text = 'pressureBased'

    if (nc := root.find('numericalConditions', namespaces=_nsmap)) is not None:
        if (dbsp := nc.find('densityBasedSolverParameters', namespaces=_nsmap)) is not None:
            logger.debug('    Removing densityBasedSolverParameters')
            nc.remove(dbsp)

    for b in root.findall('regions/region/boundaryConditions/boundaryCondition', namespaces=_nsmap):
        if b.find('fan', namespaces=_nsmap) is None:
            logger.debug(f'    Adding "fan" to  {b}')
            b.insert(21,
                     E('fan',
                        E('reverseDirection', 'false')))

        p = b.find('wall', namespaces=_nsmap)
        if p.find('heatTransfer', namespaces=_nsmap) is None:
            logger.debug(f'    Replacing "temperature" to "heatTransfer" in {p}')
            e = p.find('temperature', namespaces=_nsmap)
            e.tag = f'{{{_ns}}}heatTransfer'
            e.insert(3,
                     etree.fromstring(f'<temperatureDistributionName xmlns="{_ns}">00000000-0000-0000-0000-000000000000</temperatureDistributionName>'))

        p = b.find('velocityInlet/velocity', namespaces=_nsmap)
        if p.find('coordinateSystem', namespaces=_nsmap) is None:
            logger.debug(f'    Adding "coordinateSystem" to {p}')
            child = etree.Element(f'{{{_ns}}}coordinateSystem')
            child.text = 'cartesian'
            p.insert(1, child)

            t = p.find('component', namespaces=_nsmap)
            logger.debug(f'    Replacing "spatialDistribution" in {t}')
            old = t.find('spatialDistribution', namespaces=_nsmap)
            table = getFileData(path, old.text)
            if table is not None:
                e = etree.fromstring(f'''
                    <spatialDistribution xmlns="https://foamflow.org">
                        <x>{" ".join(table[0])}</x>
                        <y>{" ".join(table[1])}</y>
                        <z>{" ".join(table[2])}</z>
                        <vx>{" ".join(table[3])}</vx>
                        <vy>{" ".join(table[4])}</vy>
                        <vz>{" ".join(table[5])}</vz>
                    </spatialDistribution>
                ''')
            else:
                e = etree.fromstring('''
                    <spatialDistribution xmlns="https://foamflow.org">
                        <x>0</x>
                        <y>0</y>
                        <z>0</z>
                        <vx>0</vx>
                        <vy>0</vy>
                        <vz>0</vz>
                    </spatialDistribution>
                ''')
            t.replace(old, e)

            t = p.find('magnitudeNormal', namespaces=_nsmap)
            logger.debug(f'    Removing "spatialDistribution" from {t}')
            t.remove(t.find('spatialDistribution', namespaces=_nsmap))

            e = etree.fromstring('''
                <localCylindrical xmlns="https://foamflow.org">
                    <profile>constant</profile>
                    <constant>
                        <axialVelocity>0</axialVelocity>
                        <radialVelocity>0</radialVelocity>
                        <angularSpeed>0</angularSpeed>
                    </constant>
                    <temporalDistribution>
                        <t>0</t>
                        <u>0</u>
                        <v>0</v>
                        <omega>0</omega>
                    </temporalDistribution>
                    <axisOrigin>
                        <x>0</x>
                        <y>0</y>
                        <z>0</z>
                    </axisOrigin>
                    <axisDirection>
                        <x>0</x>
                        <y>0</y>
                        <z>1</z>
                    </axisDirection>
                </localCylindrical>
            ''')
            p.append(e)

        p = b.find('turbulence', namespaces=_nsmap)
        if p.find('transitionSST', namespaces=_nsmap) is None:
            logger.debug(f'    Adding "transitionSST" to {p}')
            e = E('transitionSST',
                    E('intermittency',          '1'),
                    E('momentumThicknessRe',    '200'))
            p.insert(2, e)

        p = b.find('temperature', namespaces=_nsmap)
        old = p.find('spatialDistribution', namespaces=_nsmap)
        if old.find('x', namespaces=_nsmap) is None:
            logger.debug(f'    Replacing File Data of {old} with element')
            table = getFileData(path, old.text)
            if table is not None:
                e = etree.fromstring(f'''
                    <spatialDistribution xmlns="https://foamflow.org">
                        <x>{" ".join(table[0])}</x>
                        <y>{" ".join(table[1])}</y>
                        <z>{" ".join(table[2])}</z>
                        <v>{" ".join(table[3])}</v>
                    </spatialDistribution>
                ''')
            else:
                e = etree.fromstring('''
                    <spatialDistribution xmlns="https://foamflow.org">
                        <x>0</x>
                        <y>0</y>
                        <z>0</z>
                        <v>0</v>
                    </spatialDistribution>
                ''')
            p.replace(old, e)

        if b.find('fallbackBoundary', namespaces=_nsmap) is None:
            logger.debug(f'    Adding "fallbackBoundary" to {b}')
            coupled = b.find('coupledBoundary', namespaces=_nsmap)
            e = etree.Element(f'{{{_ns}}}fallbackBoundary')
            e.text = '0'
            b.insert(list(b).index(coupled) + 1, e)

    for p in root.findall('regions/region/initialization/initialValues', namespaces=_nsmap):
        if p.find('intermittency', namespaces=_nsmap) is None:
            logger.debug(f'    Adding "intermittency", "momentumThicknessRe" to {p}')
            p.insert(6, E('intermittency',          '1'))
            p.insert(7, E('momentumThicknessRe',    '200'))

    for p in root.findall('monitors/*/*', namespaces=_nsmap):
        if p.find('uuid', namespaces=_nsmap) is None:
            logger.debug(f'    Adding "uuid", "functionName" to {p}')
            p.insert(0, E('uuid',
                          str(uuid4())))
            p.append(E('functionName',
                       p.find('name', namespaces=_nsmap).text))



    motionDefinitions = []
    order: int = 1
    for p in root.findall('regions/region[name=""]/cellZones/cellZone', namespaces=_nsmap):
        zoneType = p.find('zoneType', namespaces=_nsmap)
        if zoneType.text == 'slidingMesh':
            zoneType.text = 'none'
            czid   = p.attrib['czid']
            czname = p.find('name', namespaces=_nsmap).text
            ox = p.find('slidingMesh/rotationAxisOrigin/x', namespaces=_nsmap).text
            oy = p.find('slidingMesh/rotationAxisOrigin/y', namespaces=_nsmap).text
            oz = p.find('slidingMesh/rotationAxisOrigin/z', namespaces=_nsmap).text
            dx = p.find('slidingMesh/rotationAxisDirection/x', namespaces=_nsmap).text
            dy = p.find('slidingMesh/rotationAxisDirection/y', namespaces=_nsmap).text
            dz = p.find('slidingMesh/rotationAxisDirection/z', namespaces=_nsmap).text
            rpm = p.find('slidingMesh/rotatingSpeed', namespaces=_nsmap).text

            md = E('motionDefinition',
                E('uuid', str(uuid4())),
                E('name', f'moving_{czname}'),
                E('order', str(order)),
                E('motionFunctions',
                    E('motionFunction',
                        E('uuid', str(uuid4())),
                        E('order', '1'),
                        E('functionType', 'rotation'),
                        E('origin',
                            E('x', ox),
                            E('y', oy),
                            E('z', oz)),
                        E('axis',
                            E('x', dx),
                            E('y', dy),
                            E('z', dz)),
                        E('rpm', rpm),
                        E('velocity',         E('x', '0'), E('y', '0'), E('z', '0')),
                        E('angularAmplitude', E('x', '0'), E('y', '0'), E('z', '0')),
                        E('linearAmplitude',  E('x', '0'), E('y', '0'), E('z', '0')),
                        E('frequency', '0'),
                        E('positions',
                            E('t', ''),
                            E('surge', ''),
                            E('sway', ''),
                            E('heave', ''),
                            E('roll', ''),
                            E('pitch', ''),
                            E('yaw', '')))),
                E('cellZones', czid))

            motionDefinitions.append(md)
            order += 1

    for p in root.findall('regions/region/cellZones/cellZone', namespaces=_nsmap):
        slidingMesh = p.find('slidingMesh', namespaces=_nsmap)
        if slidingMesh is not None:
            p.remove(slidingMesh)

    if (p := root.find('dynamicMesh', namespaces=_nsmap)) is None:
        p = E('dynamicMesh',
                 E('motionType', 'movingCellZone' if motionDefinitions else 'none'),
                 E('movingCellZone', *motionDefinitions),
                 E('movingBoundary'),  # each boundary will be added later in dynamic mesh service
                 E('rigidBodyDynamics',
                    E('rigidBodySolverType',
                        E('solverType', 'newmark'),
                        E('velocityIntegrationCoefficient', '0.5'),
                        E('positionIntegrationCoefficient', '0.25'),
                        E('offCenteringAccelerationCoefficient', '0.5'),
                        E('offCenteringVelocityCoefficient', '0.5')
                    ),
                    E('accelerationRelaxationFactor', '1.0'),   # v13 rigidBodyMotion.C:65 (no rigid body ran before)
                    E('accelerationDampingFactor', '1.0'),
                    E('bodies')
                 )
            )
        index = root.index(root.find('regions', namespaces=_nsmap))
        root.insert(index + 1, p)


    ## This is for development. Remove this block before releasing v26.2.0
    for p in root.findall('dynamicMesh/movingBoundary/boundary', namespaces=_nsmap):
        if p.find('useFixedNormal', namespaces=_nsmap) is None:
            index = p.index(p.find('normal', namespaces=_nsmap))
            pointMotionType = p.find('pointMotionType', namespaces=_nsmap)
            if pointMotionType.text == 'normal':
                p.insert(index, E('useFixedNormal', True))
                pointMotionType.text = 'slip'
            else:
                p.insert(index, E('useFixedNormal', False))

        pointMotionType = p.find('pointMotionType', namespaces=_nsmap)
        if pointMotionType.text in ['cyclic', 'symmetry', 'empty', 'wedge']:
            pointMotionType.text = 'fixed'
    root.set('version', '13')


def _version_13(root: etree.Element, path):
    logger.debug('  Upgrading to v14')


    # Add radiationModels to models section if missing
    if (p := root.find('models', namespaces=_nsmap)) is not None:
        if p.find('radiationModels', namespaces=_nsmap) is None:
            logger.debug('    Adding "radiationModels" to models')

            e = etree.fromstring(
                '<radiationModels xmlns="https://foamflow.org">'
                '  <model>off</model>'
                '  <absorptionEmissionModel>constant</absorptionEmissionModel>'
                '  <absorptivity>0.5</absorptivity>'
                '  <emissivity>0.5</emissivity>'
                '  <fvDOM>'
                '    <nPhi>2</nPhi>'
                '    <nTheta>2</nTheta>'
                '    <maxIter>50</maxIter>'
                '    <tolerance>0</tolerance>'
                '  </fvDOM>'
                '</radiationModels>')

            # Insert after speciesModels
            species = p.find('speciesModels', namespaces=_nsmap)
            if species is not None:
                idx = list(p).index(species)
                p.insert(idx + 1, e)
            else:
                p.append(e)
    root.set('version', '14')


def _default_interaction_models():
    return etree.fromstring(
        '<interactionModels xmlns="https://foamflow.org">'
        '  <driftFlux>'
        '    <relativeVelocityModel>simple</relativeVelocityModel>'
        '    <V0><x>0</x><y>0</y><z>0</z></V0>'
        '    <a>0</a>'
        '    <residualAlpha>1e-6</residualAlpha>'
        '  </driftFlux>'
        '  <eulerEuler>'
        '    <blending>'
        '      <model>linear</model>'
        '      <minFullyContinuousAlpha>0.7</minFullyContinuousAlpha>'
        '      <minPartlyContinuousAlpha>0.3</minPartlyContinuousAlpha>'
        '    </blending>'
        '    <pairs/>'
        '    <rawPhaseProperties></rawPhaseProperties>'
        '  </eulerEuler>'
        '</interactionModels>'
    )


def _version_14(root: etree.Element, path):
    logger.debug('  Upgrading to v15')

    # MRMP / FF-0841: the backfill of /models/multiphaseModels (formulation, populationBalanceEnabled,
    # solverFamily, solverModule) was removed here: the element is per region now
    # (regions/region/multiphase) and no step creates the old one. Lines kept so register citations land.
    #
    #
    #
    #
    #
    #
    #
    #

    for p in root.findall('regions/region/phaseInteractions', namespaces=_nsmap):
        if p.find('interactionModels', namespaces=_nsmap) is None:
            logger.debug(f'    Adding "interactionModels" to {p}')
            p.append(_default_interaction_models())

    if (p := root.find('models/turbulenceModels', namespaces=_nsmap)) is not None:
        if p.find('modelKey', namespaces=_nsmap) is None:
            logger.debug('    Migrating turbulence models to registry format')
            old_model = p.find('model', namespaces=_nsmap)
            old_model_val = old_model.text if old_model is not None else 'k-epsilon'
            
            sim_type = 'RAS'
            model_key = 'kEpsilon'
            
            if old_model_val == 'laminar':
                sim_type = 'laminar'
                model_key = 'laminar'
            elif old_model_val == 'inviscid':
                sim_type = 'laminar'
                model_key = 'inviscid'
            elif old_model_val == 'spalartAllmaras':
                sim_type = 'RAS'
                model_key = 'SpalartAllmaras'
            elif old_model_val == 'k-epsilon':
                sim_type = 'RAS'
                sub = p.find('k-epsilon/model', namespaces=_nsmap)
                sub_val = sub.text if sub is not None else 'standard'
                if sub_val == 'standard':
                    model_key = 'kEpsilon'
                elif sub_val == 'rng':
                    model_key = 'RNGkEpsilon'
                elif sub_val == 'realizable':
                    model_key = 'realizableKE'
            elif old_model_val == 'k-omega':
                sim_type = 'RAS'
                model_key = 'kOmegaSST'
            elif old_model_val == 'transitionSST':
                sim_type = 'RAS'
                model_key = 'kOmegaSSTLM'
            elif old_model_val == 'des':
                sim_type = 'LES'
                base = p.find('des/RANSModel', namespaces=_nsmap)
                base_val = base.text if base is not None else 'spalartAllmaras'
                shield = p.find('des/shieldingFunctions', namespaces=_nsmap)
                shield_val = shield.text if shield is not None else 'DDES'
                if base_val == 'spalartAllmaras':
                    if shield_val == 'DDES':
                        model_key = 'SpalartAllmarasDDES'
                    else:
                        model_key = 'SpalartAllmarasIDDES'
                else:
                    model_key = 'kOmegaSSTDES'
            elif old_model_val == 'les':
                sim_type = 'LES'
                sub = p.find('les/subgridScaleModel', namespaces=_nsmap)
                sub_val = sub.text if sub is not None else 'Smagorinsky'
                if sub_val == 'Smagorinsky':
                    model_key = 'Smagorinsky'
                elif sub_val == 'WALE':
                    model_key = 'WALE'
                elif sub_val == 'kEqn':
                    model_key = 'kEqn'
                elif sub_val == 'dynamicKEqn':
                    model_key = 'dynamicKEqn'

            ep_node = p.find('energyPrandtlNumber', namespaces=_nsmap)
            wp_node = p.find('wallPrandtlNumber', namespaces=_nsmap)
            ts_node = p.find('turbulentSchmidtNumber', namespaces=_nsmap)
            
            ep_val = ep_node.text if ep_node is not None else '1'
            wp_val = wp_node.text if wp_node is not None else '0.85'
            ts_val = ts_node.text if ts_node is not None else '0.7'
            
            if ep_node is not None:
                p.remove(ep_node)
            if wp_node is not None:
                p.remove(wp_node)
            if ts_node is not None:
                p.remove(ts_node)
                
            p.append(E('simulationType', sim_type))
            p.append(E('modelKey', model_key))
            p.append(E('turbulence', 'true' if sim_type != 'laminar' else 'false'))
            p.append(E('printCoeffs', 'false'))
            p.append(E('thermal', E('energyPrandtlNumber', ep_val), E('wallPrandtlNumber', wp_val)))
            p.append(E('speciesAndScalars', E('turbulentSchmidtNumber', ts_val)))

    root.set('version', '15')


def _version_15(root: etree.Element, path):
    logger.debug('  Upgrading to v16')

    dpm = root.find('.//DPMModels', namespaces=_nsmap)
    if dpm is not None:
        has_legacy = dpm.find('properties', namespaces=_nsmap) is not None
        if has_legacy:
            # Preserve user-configured injections across the schema migration;
            # the injections element is part of the multi-cloud schema too.
            injections = dpm.find('injections', namespaces=_nsmap)
            dpm.clear()
            enabled = etree.SubElement(dpm, f'{{{_ns}}}enabled')
            enabled.text = 'false'
            default_coupling = etree.SubElement(dpm, f'{{{_ns}}}defaultCoupling')
            default_coupling.text = 'twoWayFvModel'
            etree.SubElement(dpm, f'{{{_ns}}}clouds')
            if injections is not None:
                dpm.append(injections)
            else:
                etree.SubElement(dpm, f'{{{_ns}}}injections')
            logger.warning('Legacy DPM / Lagrangian configuration was migrated to the OpenFOAM v13 multi-cloud schema (injections preserved).')

    root.set('version', '16')


def _version_16(root: etree.Element, path):
    logger.debug('  Upgrading to v17')

    rad = root.find('.//radiationModels', namespaces=_nsmap)
    if rad is not None:
        model_el = rad.find('absorptionEmissionModel', namespaces=_nsmap)
        abs_val = rad.find('absorptivity', namespaces=_nsmap)
        emi_val = rad.find('emissivity', namespaces=_nsmap)
        
        abs_model = model_el.text if model_el is not None else 'constant'
        val_abs = abs_val.text if abs_val is not None else '0.5'
        val_emi = emi_val.text if emi_val is not None else '0.5'
        
        for el in (model_el, abs_val, emi_val):
            if el is not None:
                rad.remove(el)
                
        ae = etree.SubElement(rad, f'{{{_ns}}}absorptionEmission')
        etree.SubElement(ae, f'{{{_ns}}}model').text = abs_model
        const_ae = etree.SubElement(ae, f'{{{_ns}}}constant')
        etree.SubElement(const_ae, f'{{{_ns}}}absorptivity').text = val_abs
        etree.SubElement(const_ae, f'{{{_ns}}}emissivity').text = val_emi
        etree.SubElement(const_ae, f'{{{_ns}}}E').text = '0.0'
        
        grey = etree.SubElement(ae, f'{{{_ns}}}greyMean')
        etree.SubElement(grey, f'{{{_ns}}}lookUpTableFileName').text = ''  # empty, not the literal two-character '""' (FF-0048)
        etree.SubElement(grey, f'{{{_ns}}}species').text = ''
        etree.SubElement(grey, f'{{{_ns}}}rawCoeffs').text = ''
        
        wb = etree.SubElement(ae, f'{{{_ns}}}wideBand')
        etree.SubElement(wb, f'{{{_ns}}}bands').text = '4'
        etree.SubElement(wb, f'{{{_ns}}}species').text = ''
        etree.SubElement(wb, f'{{{_ns}}}rawCoeffs').text = ''
        
        etree.SubElement(ae, f'{{{_ns}}}expertRaw').text = ''
        
        sc = etree.SubElement(rad, f'{{{_ns}}}scatter')
        etree.SubElement(sc, f'{{{_ns}}}model').text = 'none'
        const_sc = etree.SubElement(sc, f'{{{_ns}}}constant')
        etree.SubElement(const_sc, f'{{{_ns}}}sigma').text = '0.0'
        etree.SubElement(sc, f'{{{_ns}}}expertRaw').text = ''
        
        soot = etree.SubElement(rad, f'{{{_ns}}}soot')
        etree.SubElement(soot, f'{{{_ns}}}model').text = 'none'
        mf = etree.SubElement(soot, f'{{{_ns}}}mixtureFraction')
        etree.SubElement(mf, f'{{{_ns}}}sootCoeffs').text = ''
        
        freq_el = rad.find('solverFreq', namespaces=_nsmap)
        if freq_el is None:
            model_node = rad.find('model', namespaces=_nsmap)
            if model_node is not None:
                idx = rad.index(model_node) + 1
            else:
                idx = 0
            freq_el = etree.Element(f'{{{_ns}}}solverFreq')
            freq_el.text = '1'
            rad.insert(idx, freq_el)
            
        fvdom = rad.find('fvDOM', namespaces=_nsmap)
        if fvdom is not None:
            if fvdom.find('writeExplicitIntensityFields', namespaces=_nsmap) is None:
                etree.SubElement(fvdom, f'{{{_ns}}}writeExplicitIntensityFields').text = 'false'
                
        vf = etree.SubElement(rad, f'{{{_ns}}}viewFactor')
        etree.SubElement(vf, f'{{{_ns}}}enabledPatches').text = ''
        aggl = etree.SubElement(vf, f'{{{_ns}}}agglomeration')
        etree.SubElement(aggl, f'{{{_ns}}}dictMode').text = 'auto'
        etree.SubElement(aggl, f'{{{_ns}}}rawDict').text = ''
        
        pre = etree.SubElement(vf, f'{{{_ns}}}preprocess')
        etree.SubElement(pre, f'{{{_ns}}}runFaceAgglomerate').text = 'false'
        etree.SubElement(pre, f'{{{_ns}}}runViewFactorsGen').text = 'false'
        etree.SubElement(pre, f'{{{_ns}}}reuseExisting').text = 'false'
        
        sl = etree.SubElement(rad, f'{{{_ns}}}solarLoad')
        etree.SubElement(sl, f'{{{_ns}}}enabled').text = 'false'
        etree.SubElement(sl, f'{{{_ns}}}targetMode').text = 'auto'
        etree.SubElement(sl, f'{{{_ns}}}sunMode').text = 'constantVector'
        etree.SubElement(sl, f'{{{_ns}}}shadowingMethod').text = 'fastProjected'
        etree.SubElement(sl, f'{{{_ns}}}latitude').text = '0.0'
        etree.SubElement(sl, f'{{{_ns}}}longitude').text = '0.0'
        etree.SubElement(sl, f'{{{_ns}}}timezone').text = '0.0'
        etree.SubElement(sl, f'{{{_ns}}}date').text = '2026-06-01'
        etree.SubElement(sl, f'{{{_ns}}}time').text = '12:00:00'
        etree.SubElement(sl, f'{{{_ns}}}sunVector').text = '(0 0 -1)'
        etree.SubElement(sl, f'{{{_ns}}}DNI').text = '800.0'
        etree.SubElement(sl, f'{{{_ns}}}DHI').text = '100.0'
        etree.SubElement(sl, f'{{{_ns}}}GHI').text = '0.0'
        etree.SubElement(sl, f'{{{_ns}}}albedo').text = '0.2'
        etree.SubElement(sl, f'{{{_ns}}}targetPatches').text = ''
        etree.SubElement(sl, f'{{{_ns}}}occluderPatches').text = ''
        etree.SubElement(sl, f'{{{_ns}}}selfShadowing').text = 'false'

        correct_order = ['model', 'solverFreq', 'absorptionEmission', 'scatter', 'soot', 'fvDOM', 'viewFactor', 'solarLoad']
        children = list(rad)
        for child in children:
            rad.remove(child)
            
        def get_localname(node):
            return etree.QName(node).localname
            
        sorted_children = sorted(children, key=lambda n: correct_order.index(get_localname(n)) if get_localname(n) in correct_order else 999)
        for child in sorted_children:
            rad.append(child)

    root.set('version', '17')


def _version_17(root: etree.Element, path):
    logger.debug('  Upgrading to v18')

    models_node = root.find('models', namespaces=_nsmap)
    if models_node is not None:
        spec_node = models_node.find('speciesModels', namespaces=_nsmap)
        comb_node = models_node.find('combustionModels', namespaces=_nsmap)

        species_enabled = False
        if spec_node is not None:
            if spec_node.text == 'on':
                species_enabled = True

        combustion_model = 'off'
        if comb_node is not None:
            model_el = comb_node.find('model', namespaces=_nsmap)
            if model_el is not None and model_el.text:
                combustion_model = model_el.text

        workflow = 'off'
        if combustion_model == 'premixed':
            workflow = 'premixedXi'
        elif combustion_model == 'zoneCombustion':
            workflow = 'zoneCombustion'
        elif species_enabled and combustion_model != 'off':
            workflow = 'reactingMulticomponent'
        elif species_enabled:
            workflow = 'nonReactingMulticomponent'

        scw = etree.SubElement(models_node, f'{{{_ns}}}speciesCombustionWorkflow')
        etree.SubElement(scw, f'{{{_ns}}}workflowType').text = workflow
        etree.SubElement(scw, f'{{{_ns}}}selectedSpeciesModelRef').text = ''
        etree.SubElement(scw, f'{{{_ns}}}selectedCombustionModelRef').text = ''

        st = etree.SubElement(models_node, f'{{{_ns}}}speciesTransport')
        etree.SubElement(st, f'{{{_ns}}}enabled').text = 'true' if species_enabled else 'false'
        etree.SubElement(st, f'{{{_ns}}}mixtureMaterial').text = ''
        etree.SubElement(st, f'{{{_ns}}}fieldNaming').text = 'Y.<species>'
        etree.SubElement(st, f'{{{_ns}}}defaultSpecies').text = ''
        etree.SubElement(st, f'{{{_ns}}}compositionInputMode').text = 'massFraction'
        # SP-013: normalizeFractions removed (owner-approved 2026-11-23)
        etree.SubElement(st, f'{{{_ns}}}diffusionModel').text = 'FickianFourier'
        etree.SubElement(st, f'{{{_ns}}}mixtureDiffusionCoefficients').text = 'true'
        etree.SubElement(st, f'{{{_ns}}}thermalDiffusion').text = 'false'
        etree.SubElement(st, f'{{{_ns}}}turbulentSchmidtNumber').text = '0.7'

        etree.SubElement(models_node, f'{{{_ns}}}speciesDiffusionCoefficients')
        etree.SubElement(models_node, f'{{{_ns}}}binaryDiffusionCoefficients')

        chem = etree.SubElement(models_node, f'{{{_ns}}}chemistry')
        chem_enabled = 'false'
        chem_solver = 'ode'
        chem_method = 'chemistryModel'
        chem_init_step = '1e-7'

        if comb_node is not None:
            legacy_chem = comb_node.find('chemistry', namespaces=_nsmap)
            if legacy_chem is not None:
                en = legacy_chem.find('enabled', namespaces=_nsmap)
                solv = legacy_chem.find('solver', namespaces=_nsmap)
                meth = legacy_chem.find('method', namespaces=_nsmap)
                istep = legacy_chem.find('initialChemicalTimeStep', namespaces=_nsmap)

                if en is not None and en.text == 'on':
                    chem_enabled = 'true'
                if solv is not None and solv.text:
                    chem_solver = solv.text
                if meth is not None and meth.text:
                    if meth.text == 'standard':
                        chem_method = 'chemistryModel'
                    else:
                        chem_method = meth.text
                if istep is not None and istep.text:
                    chem_init_step = istep.text

        etree.SubElement(chem, f'{{{_ns}}}enabled').text = chem_enabled
        etree.SubElement(chem, f'{{{_ns}}}solver').text = chem_solver
        etree.SubElement(chem, f'{{{_ns}}}method').text = chem_method
        etree.SubElement(chem, f'{{{_ns}}}initialChemicalTimeStep').text = chem_init_step
        # DF-06 (2026-12-07): maxChemicalTimeStep absent = v13 great (basicChemistryModel.C:69)
        etree.SubElement(chem, f'{{{_ns}}}log').text = 'false'
        etree.SubElement(chem, f'{{{_ns}}}cpuLoad').text = 'false'
        etree.SubElement(chem, f'{{{_ns}}}jacobian').text = 'fast'

        px = etree.SubElement(models_node, f'{{{_ns}}}premixedXi')
        px_enabled = 'true' if combustion_model == 'premixed' else 'false'
        etree.SubElement(px, f'{{{_ns}}}enabled').text = px_enabled

        # T9-R2: the legacy xiProfile setting was removed here; lines kept so register citations still land.
        #
        #
        #
        #
        #
        #
        #
        #
        px_fuel = ''
        px_eq = '1.0'
        px_xi = 'unstrained'
        px_su = 'algebraic'

        if comb_node is not None:
            legacy_pre = comb_node.find('premixed', namespaces=_nsmap)
            if legacy_pre is not None:
                fl = legacy_pre.find('fuel', namespaces=_nsmap)
                eq = legacy_pre.find('equivalenceRatio', namespaces=_nsmap)
                xi_m = legacy_pre.find('xiModel', namespaces=_nsmap)
                su_m = legacy_pre.find('suModel', namespaces=_nsmap)

                if fl is not None and fl.text:
                    px_fuel = fl.text
                if eq is not None and eq.text:
                    px_eq = eq.text
                if xi_m is not None and xi_m.text:
                    px_xi = xi_m.text
                if su_m is not None and su_m.text:
                    px_su = su_m.text

        etree.SubElement(px, f'{{{_ns}}}fuel').text = px_fuel
        etree.SubElement(px, f'{{{_ns}}}oxidizer').text = ''
        etree.SubElement(px, f'{{{_ns}}}equivalenceRatio').text = px_eq
        etree.SubElement(px, f'{{{_ns}}}laminarFlameSpeedModel').text = px_su
        etree.SubElement(px, f'{{{_ns}}}flameWrinklingModel').text = px_xi

        px_xiModel = px_xi
        px_suModel = px_su
        px_fsc = 'constant'
        px_xiCoeff = '0.62'
        px_xiShapeCoeff = '1.0'
        px_uPrimeCoeff = '1.0'
        px_constantSu = '0.4'
        px_gulders = {'W': '0.446', 'eta': '0.12', 'xi': '4.95', 'alpha': '1.77', 'beta': '-0.2'}

        if comb_node is not None:
            legacy_pre = comb_node.find('premixed', namespaces=_nsmap)
            if legacy_pre is not None:
                for tag, default in [('xiModel', px_xiModel), ('suModel', px_suModel),
                                     ('flameSpeedCorrelation', px_fsc),
                                     ('xiCoeff', px_xiCoeff), ('xiShapeCoeff', px_xiShapeCoeff),
                                     ('uPrimeCoeff', px_uPrimeCoeff), ('constantSu', px_constantSu)]:
                    el = legacy_pre.find(tag, namespaces=_nsmap)
                    if el is not None and el.text:
                        if tag == 'xiModel': px_xiModel = el.text
                        elif tag == 'suModel': px_suModel = el.text
                        elif tag == 'flameSpeedCorrelation': px_fsc = el.text
                        elif tag == 'xiCoeff': px_xiCoeff = el.text
                        elif tag == 'xiShapeCoeff': px_xiShapeCoeff = el.text
                        elif tag == 'uPrimeCoeff': px_uPrimeCoeff = el.text
                        elif tag == 'constantSu': px_constantSu = el.text
                gul = legacy_pre.find('gulders', namespaces=_nsmap)
                if gul is not None:
                    for g_tag in ('W', 'eta', 'xi', 'alpha', 'beta'):
                        g_el = gul.find(g_tag, namespaces=_nsmap)
                        if g_el is not None and g_el.text:
                            px_gulders[g_tag] = g_el.text

        etree.SubElement(px, f'{{{_ns}}}xiModel').text = px_xiModel
        etree.SubElement(px, f'{{{_ns}}}suModel').text = px_suModel
        etree.SubElement(px, f'{{{_ns}}}flameSpeedCorrelation').text = px_fsc
        etree.SubElement(px, f'{{{_ns}}}xiCoeff').text = px_xiCoeff
        etree.SubElement(px, f'{{{_ns}}}xiShapeCoeff').text = px_xiShapeCoeff
        etree.SubElement(px, f'{{{_ns}}}uPrimeCoeff').text = px_uPrimeCoeff
        etree.SubElement(px, f'{{{_ns}}}constantSu').text = px_constantSu
        gul_el = etree.SubElement(px, f'{{{_ns}}}gulders')
        for g_tag in ('W', 'eta', 'xi', 'alpha', 'beta'):
            etree.SubElement(gul_el, f'{{{_ns}}}{g_tag}').text = px_gulders[g_tag]
        etree.SubElement(px, f'{{{_ns}}}ignitionSites')

        px_fields = etree.SubElement(px, f'{{{_ns}}}fields')
        etree.SubElement(px_fields, f'{{{_ns}}}b').text = 'true'
        etree.SubElement(px_fields, f'{{{_ns}}}ft').text = 'false'
        etree.SubElement(px_fields, f'{{{_ns}}}fu').text = 'false'
        etree.SubElement(px_fields, f'{{{_ns}}}egr').text = 'false'
        etree.SubElement(px_fields, f'{{{_ns}}}Xi').text = 'true'
        etree.SubElement(px_fields, f'{{{_ns}}}Su').text = 'true'

    root.set('version', '18')


def _version_18(root: etree.Element, path):
    logger.debug('  Upgrading to v19')

    film = root.find('.//filmModels', namespaces=_nsmap)
    if film is not None:
        legacy_model = 'off'
        model_el = film.find('model', namespaces=_nsmap)
        if model_el is not None and model_el.text:
            legacy_model = model_el.text

        isothermal = film.find('isothermal', namespaces=_nsmap)
        film_region = ''
        film_patch = ''
        density = '1000'
        viscosity = '1e-6'
        surface_tension = '0.07'
        ejection_model = 'none'
        delta_stable = '0.0'

        if isothermal is not None:
            fr = isothermal.find('filmRegionName', namespaces=_nsmap)
            if fr is not None and fr.text:
                film_region = fr.text

            fp = isothermal.find('filmPatch', namespaces=_nsmap)
            if fp is not None and fp.text:
                film_patch = fp.text

            lp = isothermal.find('liquidProperties', namespaces=_nsmap)
            if lp is not None:
                d = lp.find('density', namespaces=_nsmap)
                if d is not None and d.text:
                    density = d.text
                v = lp.find('viscosity', namespaces=_nsmap)
                if v is not None and v.text:
                    viscosity = v.text
                s = lp.find('surfaceTension', namespaces=_nsmap)
                if s is not None and s.text:
                    surface_tension = s.text

            ej = isothermal.find('ejection', namespaces=_nsmap)
            if ej is not None:
                em = ej.find('model', namespaces=_nsmap)
                if em is not None and em.text:
                    ejection_model = em.text
                ds = ej.find('deltaStable', namespaces=_nsmap)
                if ds is not None and ds.text:
                    delta_stable = ds.text

        enabled_val = 'true' if legacy_model != 'off' else 'false'
        solver_module = 'isothermalFilm' if legacy_model == 'isothermal' else 'film'

        etree.SubElement(film, f'{{{_ns}}}enabled').text = enabled_val
        etree.SubElement(film, f'{{{_ns}}}solverModule').text = solver_module
        etree.SubElement(film, f'{{{_ns}}}couplingMode').text = 'coupled' if film_region else 'standalone'
        etree.SubElement(film, f'{{{_ns}}}filmRegionName').text = film_region
        etree.SubElement(film, f'{{{_ns}}}primaryRegionName').text = 'fluid'

        reg_el = etree.SubElement(film, f'{{{_ns}}}region')
        etree.SubElement(reg_el, f'{{{_ns}}}sourcePatches').text = film_patch
        etree.SubElement(reg_el, f'{{{_ns}}}filmWallPatches').text = ''
        etree.SubElement(reg_el, f'{{{_ns}}}filmSurfacePatches').text = ''

        fields_el = etree.SubElement(film, f'{{{_ns}}}fields')
        etree.SubElement(fields_el, f'{{{_ns}}}delta').text = '1e-4'
        u_el = etree.SubElement(fields_el, f'{{{_ns}}}U')
        etree.SubElement(u_el, f'{{{_ns}}}x').text = '0'
        etree.SubElement(u_el, f'{{{_ns}}}y').text = '0'
        etree.SubElement(u_el, f'{{{_ns}}}z').text = '0'
        etree.SubElement(fields_el, f'{{{_ns}}}p').text = '0.0'
        etree.SubElement(fields_el, f'{{{_ns}}}alpha').text = '1.0'

        mat_el = etree.SubElement(film, f'{{{_ns}}}material')
        etree.SubElement(mat_el, f'{{{_ns}}}materialID').text = ''
        etree.SubElement(mat_el, f'{{{_ns}}}density').text = density
        etree.SubElement(mat_el, f'{{{_ns}}}viscosity').text = viscosity
        etree.SubElement(mat_el, f'{{{_ns}}}surfaceTension').text = surface_tension

        mt_el = etree.SubElement(film, f'{{{_ns}}}momentumTransport')
        etree.SubElement(mt_el, f'{{{_ns}}}simulationType').text = 'laminar'
        etree.SubElement(mt_el, f'{{{_ns}}}model').text = 'none'

        th_el = etree.SubElement(film, f'{{{_ns}}}thermal')
        etree.SubElement(th_el, f'{{{_ns}}}enabled').text = 'false'
        etree.SubElement(th_el, f'{{{_ns}}}temperature').text = '300'
        etree.SubElement(th_el, f'{{{_ns}}}thermophysicalTransportModel').text = 'none'

        int_el = etree.SubElement(film, f'{{{_ns}}}interactions')
        fct_el = etree.SubElement(int_el, f'{{{_ns}}}filmCloudTransfer')
        fct_enabled = 'true' if ejection_model != 'none' else 'false'
        etree.SubElement(fct_el, f'{{{_ns}}}enabled').text = fct_enabled
        etree.SubElement(fct_el, f'{{{_ns}}}ejectionModel').text = ejection_model
        etree.SubElement(fct_el, f'{{{_ns}}}deltaStable').text = delta_stable

        fvt_el = etree.SubElement(int_el, f'{{{_ns}}}filmVoFTransfer')
        etree.SubElement(fvt_el, f'{{{_ns}}}enabled').text = 'false'

        num_el = etree.SubElement(film, f'{{{_ns}}}numerics')
        etree.SubElement(num_el, f'{{{_ns}}}maxCo').text = '1.0'
        etree.SubElement(num_el, f'{{{_ns}}}maxDeltaT').text = '1.0'
        pimp_el = etree.SubElement(num_el, f'{{{_ns}}}pimple')
        etree.SubElement(pimp_el, f'{{{_ns}}}nOuterCorrectors').text = '1'
        etree.SubElement(pimp_el, f'{{{_ns}}}nCorrectors').text = '1'
        etree.SubElement(pimp_el, f'{{{_ns}}}nNonOrthogonalCorrectors').text = '0'
        etree.SubElement(num_el, f'{{{_ns}}}schemes').text = ''
        etree.SubElement(num_el, f'{{{_ns}}}solution').text = ''

        exp_el = etree.SubElement(film, f'{{{_ns}}}expert')
        etree.SubElement(exp_el, f'{{{_ns}}}rawOverrides').text = ''

    root.set('version', '19')


def _version_19(root: etree.Element, path):
    logger.debug('  Upgrading to v20')

    film = root.find('.//filmModels', namespaces=_nsmap)
    if film is not None:
        fct = film.find('.//interactions/filmCloudTransfer', namespaces=_nsmap)
        if fct is not None:
            if fct.find(f'{{{_ns}}}targetCloudRegion') is None:
                etree.SubElement(fct, f'{{{_ns}}}targetCloudRegion').text = 'cloud'
            if fct.find(f'{{{_ns}}}dCoeff') is None:
                etree.SubElement(fct, f'{{{_ns}}}dCoeff').text = '3.3'  # DF-08: BrunDripping.C:58

        fvt = film.find('.//interactions/filmVoFTransfer', namespaces=_nsmap)
        if fvt is not None:
            if fvt.find(f'{{{_ns}}}targetVoFRegion') is None:
                etree.SubElement(fvt, f'{{{_ns}}}targetVoFRegion').text = 'fluid'
            if fvt.find(f'{{{_ns}}}targetPhase') is None:
                etree.SubElement(fvt, f'{{{_ns}}}targetPhase').text = 'liquid'
            if fvt.find(f'{{{_ns}}}deltaFactorToVoF') is None:
                etree.SubElement(fvt, f'{{{_ns}}}deltaFactorToVoF').text = '0.0'
            if fvt.find(f'{{{_ns}}}alphaToVoF') is None:
                etree.SubElement(fvt, f'{{{_ns}}}alphaToVoF').text = '0.0'
            if fvt.find(f'{{{_ns}}}transferRateCoeff') is None:
                etree.SubElement(fvt, f'{{{_ns}}}transferRateCoeff').text = '0.0'

        reg = film.find('region', namespaces=_nsmap)
        if reg is not None:
            if reg.find(f'{{{_ns}}}meshMode') is None:
                etree.SubElement(reg, f'{{{_ns}}}meshMode').text = 'existing'
            if reg.find(f'{{{_ns}}}extrudeModel') is None:
                etree.SubElement(reg, f'{{{_ns}}}extrudeModel').text = 'linearNormal'
            if reg.find(f'{{{_ns}}}nLayers') is None:
                etree.SubElement(reg, f'{{{_ns}}}nLayers').text = '1'
            if reg.find(f'{{{_ns}}}thickness') is None:
                etree.SubElement(reg, f'{{{_ns}}}thickness').text = '1e-4'

    for bc in root.findall('.//boundaryConditions/boundaryCondition', namespaces=_nsmap):
        if bc.find(f'{{{_ns}}}film') is None:
            film_bc = etree.SubElement(bc, f'{{{_ns}}}film')
            etree.SubElement(film_bc, f'{{{_ns}}}delta').text = 'zeroGradient'
            etree.SubElement(film_bc, f'{{{_ns}}}U').text = 'noSlip'
            etree.SubElement(film_bc, f'{{{_ns}}}p').text = 'zeroGradient'
            etree.SubElement(film_bc, f'{{{_ns}}}T').text = 'zeroGradient'
            etree.SubElement(film_bc, f'{{{_ns}}}contactAngle').text = '90.0'
            sv = etree.SubElement(film_bc, f'{{{_ns}}}surfaceVelocity')
            etree.SubElement(sv, f'{{{_ns}}}x').text = '0'
            etree.SubElement(sv, f'{{{_ns}}}y').text = '0'
            etree.SubElement(sv, f'{{{_ns}}}z').text = '0'
            etree.SubElement(film_bc, f'{{{_ns}}}neighborRegion').text = ''
            etree.SubElement(film_bc, f'{{{_ns}}}neighborPatch').text = ''

    root.set('version', '20')


def _version_20(root: etree.Element, path):
    logger.debug('  Upgrading to v21')
    for p in root.findall(f'.//{{{_ns}}}radiativeFluxRelaxation', namespaces=_nsmap):
        p.getparent().remove(p)
    root.set('version', '21')


def _version_21(root: etree.Element, path):
    logger.debug('  Upgrading to v22')
    
    def ensure_vector(parent, name, values, index=None):
        if parent is None or parent.find(name, namespaces=_nsmap) is not None:
            return None
        vector = E(name)
        for axis, value in zip(('x', 'y', 'z'), values):
            vector.append(E(axis, str(value)))
        if index is None:
            parent.append(vector)
        else:
            parent.insert(index, vector)

    for porous in root.findall('.//regions/region/cellZones/cellZone/porous', namespaces=_nsmap):
        darcy = porous.find('darcyForchheimer', namespaces=_nsmap)
        ensure_vector(darcy, 'origin', ('0', '0', '0'), 0)

        power_law = porous.find('powerLaw', namespaces=_nsmap)
        ensure_vector(power_law, 'origin', ('0', '0', '0'))
        ensure_vector(power_law, 'direction1Vector', ('1', '0', '0'))
        ensure_vector(power_law, 'direction2Vector', ('0', '1', '0'))

    root.set('version', '22')


def _version_22(root: etree.Element, path):
    logger.debug('  Upgrading to v23')

    # Restore the injections element under DPMModels (removed by the
    # 2026-06 multi-cloud rewrite; re-added so injection definitions persist).
    dpm = root.find('.//DPMModels', namespaces=_nsmap)
    if dpm is not None and dpm.find('injections', namespaces=_nsmap) is None:
        etree.SubElement(dpm, f'{{{_ns}}}injections')

    root.set('version', '23')


def _version_23(root: etree.Element, path):
    # v23 -> v24: Results overhaul typed display items.
    # New elements (graphic/renderOptions, displayItem/itemType,
    # displayItem/properties) are all optional with defaults handled by
    # Graphic.fromElement / DisplayItem.fromElement, so only the version
    # number needs bumping.
    root.set('version', '24')


def _version_24(root: etree.Element, path):
    # v24 -> v25: new scaffold types (pointScaffolds, isoClips).
    # Insert the empty container elements so addElement() targets exist.
    scaffolds = root.find('scaffolds', namespaces=_nsmap)
    if scaffolds is not None:
        for tag in ('pointScaffolds', 'isoClips'):
            if scaffolds.find(tag, namespaces=_nsmap) is None:
                etree.SubElement(scaffolds, f'{{{_ns}}}{tag}')
    root.set('version', '25')


def _version_25(root: etree.Element, path):
    # v25 -> v26: explicit rake scaffold container.
    scaffolds = root.find('scaffolds', namespaces=_nsmap)
    if scaffolds is not None and scaffolds.find('rakeScaffolds', namespaces=_nsmap) is None:
        line = scaffolds.find('lineScaffolds', namespaces=_nsmap)
        rake = etree.Element(f'{{{_ns}}}rakeScaffolds')
        if line is not None:
            scaffolds.insert(list(scaffolds).index(line) + 1, rake)
        else:
            scaffolds.append(rake)
    root.set('version', '26')


def _version_26(root: etree.Element, path):
    # v26 -> v27: dynamic-mesh mover-type refactor. The new dynamicMesh children
    # (moverType, motionSolverFlavor, multiValveEngine, topoChanger,
    # zonesGenerator) are optional, so existing files remain valid. Seed the
    # split mover/flavor axis and lift legacy advanced topoChanger data to the
    # new first-class node.
    def _insert_after(dm, child, after_names):
        existing = list(dm)
        for name in after_names:
            anchor = dm.find(name, namespaces=_nsmap)
            if anchor is not None:
                dm.insert(existing.index(anchor) + 1, child)
                return
        dm.insert(0, child)

    def _seed_mover_type_and_flavor(dm):
        if dm is None:
            return
        motionTypeEl = dm.find('motionType', namespaces=_nsmap)
        motionType = motionTypeEl.text if motionTypeEl is not None else 'none'
        if dm.find('moverType', namespaces=_nsmap) is None:
            moverEl = etree.Element(f'{{{_ns}}}moverType')
            moverEl.text = 'motionSolver' if motionType not in (None, 'none') else 'none'
            # Insert right after motionType to satisfy the schema sequence order.
            if motionTypeEl is not None:
                dm.insert(list(dm).index(motionTypeEl) + 1, moverEl)
            else:
                dm.insert(0, moverEl)
        if dm.find('motionSolverFlavor', namespaces=_nsmap) is None:
            flavorEl = etree.Element(f'{{{_ns}}}motionSolverFlavor')
            flavorEl.text = motionType or 'none'
            _insert_after(dm, flavorEl, ('moverType', 'motionType'))

    def _lift_topo_changer(dm):
        if dm is None or dm.find('topoChanger', namespaces=_nsmap) is not None:
            return
        advanced = dm.find('advancedOptions', namespaces=_nsmap)
        if advanced is None:
            return
        legacyTopo = advanced.find('topoChanger', namespaces=_nsmap)
        if legacyTopo is None or legacyTopo.get('enabled', 'false') != 'true':
            return
        topoType = legacyTopo.findtext('type', default='none', namespaces=_nsmap) or 'none'
        if topoType == 'none':
            return
        coeffsText = advanced.findtext('topoChangerCoeffs', default='', namespaces=_nsmap)
        if not coeffsText or not coeffsText.strip():
            coeffsText = f'{{"type": "{topoType}"}}'

        topoEl = etree.Element(f'{{{_ns}}}topoChanger')
        changerTypeEl = etree.SubElement(topoEl, f'{{{_ns}}}changerType')
        changerTypeEl.text = topoType
        timesIncludeEl = etree.SubElement(topoEl, f'{{{_ns}}}timesInclude')
        timesIncludeEl.text = '$FOAM_CASE/constant/meshTimes'
        etree.SubElement(topoEl, f'{{{_ns}}}timesInline')
        etree.SubElement(topoEl, f'{{{_ns}}}repeat')
        timeDeltaEl = etree.SubElement(topoEl, f'{{{_ns}}}timeDelta')
        timeDeltaEl.text = '1e-6'
        rawCoeffsEl = etree.SubElement(topoEl, f'{{{_ns}}}rawCoeffs')
        rawCoeffsEl.text = coeffsText
        _insert_after(dm, topoEl, ('multiValveEngine', 'advancedOptions', 'rigidBodyDynamics'))

    dynamicMesh = root.find('dynamicMesh', namespaces=_nsmap)
    _seed_mover_type_and_flavor(dynamicMesh)
    _lift_topo_changer(dynamicMesh)
    if dynamicMesh is not None:
        regionMotions = dynamicMesh.find('regionMotions', namespaces=_nsmap)
        if regionMotions is not None:
            for rm in regionMotions.findall('regionMotion', namespaces=_nsmap):
                _seed_mover_type_and_flavor(rm)
                _lift_topo_changer(rm)

    root.set('version', '27')


def _version_27(root: etree.Element, path):
    # v27 -> v28: optional <material>/openfoamName (explicit OpenFOAM phase/field
    # identity). Absent => derived from the material name, so existing projects are
    # unchanged; nothing to backfill.
    root.set('version', '28')


def _version_28(root: etree.Element, path):
    # v28 -> v29: add externalDataFiles under /models/chemistry for raw data file
    # inclusion (reactions, thermo.compressibleGas). Existing projects have no
    # external files configured, so we add the empty container element.
    ns = {'': 'https://foamflow.org'}
    chem = root.find('.//models/chemistry', namespaces=ns)
    if chem is not None:
        existing = chem.find('externalDataFiles', namespaces=ns)
        if existing is None:
            ext = etree.SubElement(chem, '{https://foamflow.org}externalDataFiles')
    root.set('version', '29')


def _version_29(root: etree.Element, path):
    # v29 -> v30: add dynamicMesh/meshSequence. Existing projects have no
    # registered per-event meshes, so the new asset layer starts disabled.
    def _seed_mesh_sequence(dm):
        if dm is None or dm.find('meshSequence', namespaces=_nsmap) is not None:
            return
        meshSequence = etree.fromstring(f'''
            <meshSequence xmlns="{_ns}">
                <enabled>false</enabled>
                <region/>
                <sourceKind>imported</sourceKind>
                <meshTimesTarget/>
                <baseMeshPolicy>none</baseMeshPolicy>
                <selectedBaseTime/>
                <events/>
            </meshSequence>
        ''')
        zones = dm.find('zonesGenerator', namespaces=_nsmap)
        regionMotions = dm.find('regionMotions', namespaces=_nsmap)
        children = list(dm)
        if zones is not None:
            dm.insert(children.index(zones) + 1, meshSequence)
        elif regionMotions is not None:
            dm.insert(children.index(regionMotions), meshSequence)
        else:
            dm.append(meshSequence)

    dynamicMesh = root.find('dynamicMesh', namespaces=_nsmap)
    _seed_mesh_sequence(dynamicMesh)
    if dynamicMesh is not None:
        regionMotions = dynamicMesh.find('regionMotions', namespaces=_nsmap)
        if regionMotions is not None:
            for rm in regionMotions.findall('regionMotion', namespaces=_nsmap):
                _seed_mesh_sequence(rm)

    root.set('version', '30')


def _version_30(root: etree.Element, path):
    # v30 -> v31: persist the motionSolverFlavor axis explicitly. v27-v30
    # projects can still derive it from motionType, but writing it removes the
    # last overload in the mover-type refactor.
    def _seed_motion_solver_flavor(dm):
        if dm is None or dm.find('motionSolverFlavor', namespaces=_nsmap) is not None:
            return
        motionTypeEl = dm.find('motionType', namespaces=_nsmap)
        moverTypeEl = dm.find('moverType', namespaces=_nsmap)
        motionType = motionTypeEl.text if motionTypeEl is not None else 'none'
        flavorEl = etree.Element(f'{{{_ns}}}motionSolverFlavor')
        flavorEl.text = motionType or 'none'
        children = list(dm)
        if moverTypeEl is not None:
            dm.insert(children.index(moverTypeEl) + 1, flavorEl)
        elif motionTypeEl is not None:
            dm.insert(children.index(motionTypeEl) + 1, flavorEl)
        else:
            dm.insert(0, flavorEl)

    dynamicMesh = root.find('dynamicMesh', namespaces=_nsmap)
    _seed_motion_solver_flavor(dynamicMesh)
    if dynamicMesh is not None:
        regionMotions = dynamicMesh.find('regionMotions', namespaces=_nsmap)
        if regionMotions is not None:
            for rm in regionMotions.findall('regionMotion', namespaces=_nsmap):
                _seed_motion_solver_flavor(rm)

    root.set('version', '31')


def _version_31(root: etree.Element, path):
    # v31 -> v32: surface tension can be a v13 model dictionary per phase pair.
    # Existing configs only stored the constant scalar <value>, so preserve that
    # and mark each pair as the constant model.
    for st in root.findall('.//surfaceTensions/surfaceTension', namespaces=_nsmap):
        mids = st.findall('mid', namespaces=_nsmap)
        value_el = st.find('value', namespaces=_nsmap)
        value = value_el.text if value_el is not None and value_el.text is not None else '0'

        if st.find('model', namespaces=_nsmap) is None:
            model_el = etree.SubElement(st, f'{{{_ns}}}model')
            model_el.text = 'constant'

        if st.find('liquidPhase', namespaces=_nsmap) is None:
            liquid_el = etree.SubElement(st, f'{{{_ns}}}liquidPhase')
            liquid_el.text = mids[0].text if mids else '0'

        if st.find('temperatureDependent', namespaces=_nsmap) is None:
            fn_el = etree.SubElement(st, f'{{{_ns}}}temperatureDependent')
            type_el = etree.SubElement(fn_el, f'{{{_ns}}}type')
            type_el.text = 'constant'
            const_el = etree.SubElement(fn_el, f'{{{_ns}}}constant')
            const_el.text = value
            etree.SubElement(fn_el, f'{{{_ns}}}table')

    root.set('version', '32')


def _version_32(root: etree.Element, path):
    # positionsCsvFile is optional on DPM pointInjection. Existing projects
    # validate without materializing the element; this migration only advances
    # the stored config version.
    root.set('version', '33')


def _default_constant_fv_models():
    return etree.fromstring(
        '<fvModels xmlns="https://foamflow.org">'
        '  <cavitation><coeffStyle>auto</coeffStyle></cavitation>'
        '  <vofTurbulenceDamping disabled="true"><delta>1e-4</delta></vofTurbulenceDamping>'
        '  <phaseLimitStabilisation disabled="true">'
        '    <field>sigma.liquid</field><rate>rLambda.liquid</rate><residualAlpha>5e-3</residualAlpha>'
        '  </phaseLimitStabilisation>'
        '  <ouForce disabled="true">'
        '    <sigma>0.090295</sigma><alpha>0.81532</alpha><kUpper>10</kUpper><kLower>7</kLower>'
        '  </ouForce>'
        '  <xiIgnition disabled="true">'
        '    <type>bXiIgnited</type><cellZone>ignition</cellZone><start>-15</start>'
        '    <duration>20</duration><strength>2</strength>'
        '    <xiCorr><type>spherical</type><cellZone>all</cellZone></xiCorr>'
        '  </xiIgnition>'
        '</fvModels>')


def _default_cell_zone_fv_models():
    return etree.fromstring(
        '<fvModels xmlns="https://foamflow.org">'
        '  <volumeBlockages/>'
        '  <solidThermalEquilibrium disabled="true"><solidPhase>solid</solidPhase></solidThermalEquilibrium>'
        '  <volumeSource disabled="true"><cellZone>volumeSource</cellZone><volumetricFlowRate>0</volumetricFlowRate></volumeSource>'
        '</fvModels>')


def _version_33(root: etree.Element, path):
    # v33 -> v34: persist constant/fvModels controls. Everything is disabled by
    # default so existing projects keep producing the same dictionaries.
    models = root.find('models', namespaces=_nsmap)
    if models is not None and models.find('fvModels', namespaces=_nsmap) is None:
        radiation = models.find('radiationModels', namespaces=_nsmap)
        insert_index = list(models).index(radiation) + 1 if radiation is not None else len(models)
        models.insert(insert_index, _default_constant_fv_models())

    # IMPORTANT: anchor to the real cell-zone definitions only. A bare
    # './/cellZone' also matches the simple-type <cellZone> string elements
    # elsewhere (e.g. models/fvModels/xiIgnition, volumeSource), and inserting
    # an fvModels child into those makes a simple-type element carry element
    # content -> schema validation fails with "type definition is simple".
    for cell_zone in root.findall('regions/region/cellZones/cellZone', namespaces=_nsmap):
        if cell_zone.find('fvModels', namespaces=_nsmap) is None:
            actuator = cell_zone.find('actuatorDisk', namespaces=_nsmap)
            insert_index = list(cell_zone).index(actuator) + 1 if actuator is not None else 3
            cell_zone.insert(insert_index, _default_cell_zone_fv_models())

    # Backfill speciesTransport fields the v34 schema now requires. The element
    # was created by an earlier migration (v17) before these existed, so pre-v34
    # projects are missing these trailing required children. They sit at the end
    # of the schema sequence, so appending any that are absent preserves order.
    for st in root.findall('models/speciesTransport', namespaces=_nsmap):
        for tag, default in (('thermophysicalTransportMode', 'openfoamDefault'),
                             ('thermophysicalTransportModel', 'unityLewisEddyDiffusivity'),
                             ('Prt', '1'),
                             ('Sct', '0.7')):
            if st.find(tag, namespaces=_nsmap) is None:
                etree.SubElement(st, f'{{{_ns}}}{tag}').text = default

    # The v34 schema restructured pressureOutletType: it added a
    # 'pressureSpecification'/'staticPressure' pair and a
    # 'backflowTemperatureSpecification'/'backflowStaticTemperature' pair.
    # Pre-v34 projects only carry the older subset, so backfill any missing
    # children in their schema-ordered positions while preserving existing
    # values.
    _pressure_outlet_order = (
        ('pressureSpecification', 'totalPressure'),
        ('totalPressure', '0'),
        ('staticPressure', '0'),
        ('nonReflective', 'false'),
        ('calculatedBackflow', 'false'),
        ('backflowTemperatureSpecification', 'totalTemperature'),
        ('backflowTotalTemperature', '300'),
        ('backflowStaticTemperature', '300'),
    )
    for po in root.findall('.//pressureOutlet', namespaces=_nsmap):
        idx = 0
        for tag, default in _pressure_outlet_order:
            existing = po.find(tag, namespaces=_nsmap)
            if existing is not None:
                idx = list(po).index(existing) + 1
            else:
                el = etree.Element(f'{{{_ns}}}{tag}')
                el.text = default
                po.insert(idx, el)
                idx += 1

    # v13 dropped the NextFOAM density-based compressible inlet/outlet BCs from
    # the boundaryCondition schema. Strip these obsolete containers from pre-v34
    # projects (the active patch is selected by physicalType, which never used
    # them in Foundation-v13 cases).
    for bc in root.findall('.//boundaryCondition', namespaces=_nsmap):
        for obsolete in ('farFieldRiemann', 'subsonicInlet',
                         'supersonicInflow', 'supersonicOutflow'):
            el = bc.find(obsolete, namespaces=_nsmap)
            if el is not None:
                bc.remove(el)

    root.set('version', '34')


def _ensure_vector(parent, name, values):
    if parent is None or parent.find(name, namespaces=_nsmap) is not None:
        return
    vector = etree.SubElement(parent, f'{{{_ns}}}{name}')
    for axis, value in zip(('x', 'y', 'z'), values):
        etree.SubElement(vector, f'{{{_ns}}}{axis}').text = value


def _version_34(root: etree.Element, path):
    logger.debug('  Upgrading to v35')

    limits = root.find('numericalConditions/advanced/limits', namespaces=_nsmap)
    if limits is not None:
        max_visc = limits.find('maximumViscosityRatio', namespaces=_nsmap)
        insert_index = list(limits).index(max_visc) if max_visc is not None else len(limits)
        for tag, default in (
                ('minimumPressureFactor', '0.5'),
                ('maximumPressureFactor', '2')):
            if limits.find(tag, namespaces=_nsmap) is None:
                el = etree.Element(f'{{{_ns}}}{tag}')
                el.text = default
                limits.insert(insert_index, el)
                insert_index += 1

    for porous in root.findall('regions/region/cellZones/cellZone/porous', namespaces=_nsmap):
        if porous.find('fixedCoeff', namespaces=_nsmap) is None:
            fixed = etree.Element(f'{{{_ns}}}fixedCoeff')
            _ensure_vector(fixed, 'alpha', ('0', '0', '0'))
            _ensure_vector(fixed, 'beta', ('0', '0', '0'))
            etree.SubElement(fixed, f'{{{_ns}}}rhoRef').text = '1'
            _ensure_vector(fixed, 'origin', ('0', '0', '0'))
            _ensure_vector(fixed, 'direction1Vector', ('1', '0', '0'))
            _ensure_vector(fixed, 'direction2Vector', ('0', '0', '1'))
            porous.append(fixed)

    root.set('version', '35')


def _version_35(root: etree.Element, path):
    logger.debug('  Upgrading to v36')

    for porous in root.findall('regions/region/cellZones/cellZone/porous', namespaces=_nsmap):
        model = porous.find('model', namespaces=_nsmap)
        if model is not None and model.text == 'powerLaw':
            model.text = 'darcyForchheimer'

        power_law = porous.find('powerLaw', namespaces=_nsmap)
        if power_law is not None:
            porous.remove(power_law)

    root.set('version', '36')


def _version_36(root: etree.Element, path):
    logger.debug('  Upgrading to v37')

    # Phase 2 added <selfShadowing> to solarLoad as a required schema element.
    # Projects created before that have a solarLoad block without it and fail
    # validation after migration. Inject the default for any solarLoad that
    # lacks it (idempotent: skipped once present). selfShadowing is the last
    # element of the solarLoad sequence, so appending keeps schema order.
    for sl in root.findall('models/radiationModels/solarLoad', namespaces=_nsmap):
        if sl.find('selfShadowing', namespaces=_nsmap) is None:
            etree.SubElement(sl, f'{{{_ns}}}selfShadowing').text = 'false'

    root.set('version', '37')


def _version_37(root: etree.Element, path):
    logger.debug('  Upgrading to v38')

    # Phase 3 (v13 parity): actuatorDisk/forceComputation (Froude /
    # variableScaling) is an ESI-OpenFOAM actuationDiskSource concept, absent
    # from OpenFOAM Foundation v13's actuationDisk fvModel. The GUI control was
    # dead (never emitted to any dictionary). Strip it from existing projects.
    for ad in root.findall('regions/region/cellZones/cellZone/actuatorDisk', namespaces=_nsmap):
        e = ad.find('forceComputation', namespaces=_nsmap)
        if e is not None:
            ad.remove(e)

    root.set('version', '38')


def _version_38(root: etree.Element, path):
    logger.debug('  Upgrading to v39')

    # Phase 4 (v13 parity): add the massSource fvModel block (disabled by
    # default) to every cellZone's fvModels. massSource is the canonical v13
    # mass-injection model (multiphaseEuler / multicomponent). massSource is the
    # last element of the fvModels sequence, so appending keeps schema order.
    for fv in root.findall('regions/region/cellZones/cellZone/fvModels', namespaces=_nsmap):
        if fv.find('massSource', namespaces=_nsmap) is None:
            e = etree.fromstring(
                '<massSource xmlns="https://foamflow.org" disabled="true">'
                '<phase></phase><massFlowRate>0</massFlowRate></massSource>')
            fv.append(e)

    root.set('version', '39')


def _version_39(root: etree.Element, path):
    logger.debug('  Upgrading to v40')

    # Phase 5 track D (v13 parity): massSource/massFlowRate becomes a typed
    # Function1 element (constant | square | scale). Rewrite the legacy scalar
    # <massFlowRate>X</massFlowRate> into the structured form, preserving X as the
    # constant rate. Idempotent: skipped once <type> is present.
    for mfr in root.findall(
            'regions/region/cellZones/cellZone/fvModels/massSource/massFlowRate',
            namespaces=_nsmap):
        if mfr.find('type', namespaces=_nsmap) is not None:
            continue
        legacy = (mfr.text or '0').strip() or '0'
        mfr.text = None
        for child in list(mfr):
            mfr.remove(child)
        structured = etree.fromstring(
            '<massFlowRate xmlns="https://foamflow.org">'
            '<type>constant</type>'
            f'<constant>{legacy}</constant>'
            '<square><amplitude>0</amplitude><frequency>0</frequency>'
            '<level>0</level><markSpace>1</markSpace></square>'
            '<scale><start>0</start><duration>0</duration><value>0</value></scale>'
            '</massFlowRate>')
        for child in list(structured):
            mfr.append(child)

    root.set('version', '40')


def _version_40(root: etree.Element, path):
    logger.debug('  Upgrading to v41')

    # Phase 5 track E (v13 parity): massSource gains a cellZone selection mode
    # (named | containsPoints) plus a point for the point-based form. Append both
    # to existing massSource blocks (idempotent: skipped once cellZoneType is
    # present). They are the last elements of the massSource sequence.
    for ms in root.findall(
            'regions/region/cellZones/cellZone/fvModels/massSource', namespaces=_nsmap):
        if ms.find('cellZoneType', namespaces=_nsmap) is None:
            etree.SubElement(ms, f'{{{_ns}}}cellZoneType').text = 'named'
        if ms.find('point', namespaces=_nsmap) is None:
            ms.append(etree.fromstring(
                '<point xmlns="https://foamflow.org"><x>0</x><y>0</y><z>0</z></point>'))

    root.set('version', '41')


def _version_41(root: etree.Element, path):
    logger.debug('  Upgrading to v42')

    # Phase 5 track F (v13 parity): add the broader fvModels families to
    # /models/fvModels (all disabled by default): isotropicDamping, waveForcing,
    # interRegionHeatTransfer, interRegionPorosityForce, rotorDisk. Idempotent.
    fvm = root.find('models/fvModels', namespaces=_nsmap)
    if fvm is not None:
        defaults = {
            'isotropicDamping': (
                '<origin><x>0</x><y>0</y><z>0</z></origin>'
                '<direction><x>-1</x><y>0</y><z>0</z></direction>'
                '<scaleStart>0</scaleStart><scaleDuration>600</scaleDuration>'
                '<lambda>0.5</lambda><value><x>2</x><y>0</y><z>0</z></value>'),
            'waveForcing': (
                '<liquidPhase>water</liquidPhase><origins></origins><directions></directions>'
                '<scaleStart>0</scaleStart><scaleDuration>0.5</scaleDuration><lambdaCoeff>5</lambdaCoeff>'),
            'interRegionHeatTransfer': (
                '<nbrRegion></nbrRegion><master>false</master>'
                '<interpolationMethod>intersection</interpolationMethod><semiImplicit>false</semiImplicit>'),
            'interRegionPorosityForce': (
                '<nbrRegion></nbrRegion><interpolationMethod>intersection</interpolationMethod>'
                '<d><x>0</x><y>0</y><z>0</z></d><f><x>0</x><y>0</y><z>0</z></f>'
                '<origin><x>0</x><y>0</y><z>0</z></origin>'
                '<e1><x>0</x><y>1</y><z>0</z></e1><e2><x>0</x><y>0</y><z>1</z></e2>'),
            'rotorDisk': (
                '<cellZone>rotatingZone</cellZone><nBlades>3</nBlades><tipEffect>0.96</tipEffect>'
                '<inletFlowType>local</inletFlowType><inletVelocity><x>0</x><y>1</y><z>0</z></inletVelocity>'
                '<origin><x>0</x><y>0</y><z>0</z></origin><axis><x>0</x><y>1</y><z>0</z></axis>'
                '<refDirection><x>0</x><y>0</y><z>1</z></refDirection><omega>1000 [rpm]</omega>'
                '<trimModel>fixedTrim</trimModel><rhoRef></rhoRef><rhoInf>1</rhoInf>'
                '<blade></blade><profiles></profiles>'),
        }
        for name, body in defaults.items():
            if fvm.find(name, namespaces=_nsmap) is None:
                fvm.append(etree.fromstring(
                    f'<{name} xmlns="https://foamflow.org" disabled="true">{body}</{name}>'))

    root.set('version', '42')


def _version_42(root: etree.Element, path):
    logger.debug('  Upgrading to v43')

    # Consolidate premixed-Xi schema: retire the legacy
    # /models/combustionModels/premixed subtree in favour of the canonical
    # /models/premixedXi tree (already populated by the v17->18 migration),
    # then drop the legacy node. (The legacy xiProfile setting, read by no
    # writer and with no v13 counterpart, was removed from the schema.)
    comb = root.find('models/combustionModels', namespaces=_nsmap)
    legacy_pre = comb.find('premixed', namespaces=_nsmap) if comb is not None else None

    # T9-R2: the legacy xiProfile setting was removed here; lines kept so register citations still land.
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    #
    if legacy_pre is not None:
        comb.remove(legacy_pre)

    root.set('version', '43')


def _version_43(root: etree.Element, path):
    logger.debug('  Upgrading to v44')

    # v43 -> v44: category-based premixed-Xi mixture thermo. Backfill the new
    # /models/premixedXi children so existing projects keep today's single-material
    # homogeneous behaviour (mixtureType=homogeneous, empty mixtureRoles). Appended
    # after <fields> to satisfy the schema sequence order.
    px = root.find('models/premixedXi', namespaces=_nsmap)
    if px is not None:
        if px.find('mixtureType', namespaces=_nsmap) is None:
            el = etree.SubElement(px, f'{{{_ns}}}mixtureType')
            el.text = 'homogeneous'
        if px.find('stoichiometricAirFuelMassRatio', namespaces=_nsmap) is None:
            el = etree.SubElement(px, f'{{{_ns}}}stoichiometricAirFuelMassRatio')
            el.text = '0'
        if px.find('mixtureRoles', namespaces=_nsmap) is None:
            etree.SubElement(px, f'{{{_ns}}}mixtureRoles')

    root.set('version', '44')


def _version_44(root: etree.Element, path):
    logger.debug('  Upgrading to v45')

    # v44 -> v45: generic per-section active-scalar init values (initialization
    # scalarFields, e.g. XiFluid b/ft/fu/egr). The new <scalarFields> elements are
    # optional (minOccurs=0), so existing projects need no structural change — they
    # are added on demand by InitializationDB. This step only bumps the version.
    root.set('version', '45')


def _version_45(root: etree.Element, path):
    logger.debug('  Upgrading to v46')

    # v45 -> v46: generic user-time (controlDict time-control). Backfill
    # /runCalculation/runConditions/userTime{type=real, engine{omega}} so existing
    # projects default to real time (today's behaviour, no userTime block emitted).
    # Appended after <timePrecision> to satisfy the schema sequence order.
    rc = root.find('runCalculation/runConditions', namespaces=_nsmap)
    if rc is not None and rc.find('userTime', namespaces=_nsmap) is None:
        ut = etree.SubElement(rc, f'{{{_ns}}}userTime')
        t = etree.SubElement(ut, f'{{{_ns}}}type')
        t.text = 'real'
        eng = etree.SubElement(ut, f'{{{_ns}}}engine')
        om = etree.SubElement(eng, f'{{{_ns}}}omega')
        om.text = '1000 [rpm]'

    root.set('version', '46')


def _version_46(root: etree.Element, path):
    logger.debug('  Upgrading to v47')

    # v46 -> v47: absolute simulation start time. Backfill
    # /runCalculation/runConditions/startTime=0 (today's behaviour: startFrom
    # latestTime, startTime 0). Appended after <userTime> to satisfy the schema
    # sequence order. A non-zero value later makes controlDict emit
    # startFrom startTime; startTime <value> and write 0/ into that time dir.
    rc = root.find('runCalculation/runConditions', namespaces=_nsmap)
    if rc is not None and rc.find('startTime', namespaces=_nsmap) is None:
        st = etree.SubElement(rc, f'{{{_ns}}}startTime')
        st.text = '0'

    root.set('version', '47')


def _version_47(root: etree.Element, path):
    logger.debug('  Upgrading to v48')

    # v47 -> v48: the rest of the v13 `forcing` base-class inputs on
    # /models/fvModels/waveForcing. forcing.C reads lambdaBoundary(Coeff)
    # (default 0) and writeForceFields (default false), and accepts a plain
    # `lambda` instead of `lambdaCoeff` (incompressibleVoF/forcedUpstreamWave).
    # Appended in schema order after <lambdaCoeff>, which is the sequence tail.
    wf = root.find('models/fvModels/waveForcing', namespaces=_nsmap)
    if wf is not None:
        for tag, default in (('lambdaBoundaryCoeff', '0'), ('lambdaValue', '0.5'),
                             ('writeForceFields', 'false'),
                             ('lambdaSpecification', 'lambdaCoeff')):
            if wf.find(tag, namespaces=_nsmap) is None:
                el = etree.SubElement(wf, f'{{{_ns}}}{tag}')
                el.text = default

    # A stated eddy viscosity on every region's initialValues. Appended last,
    # matching the schema tail, so the element order stays valid.
    for iv in root.findall('.//regions/region/initialization/initialValues',
                           namespaces=_nsmap):
        if iv.find('turbulentViscosityValue', namespaces=_nsmap) is None:
            etree.SubElement(iv, f'{{{_ns}}}turbulentViscosityValue')

    # A `sutherland` transport block saved before prandtlNumber existed fails
    # schema validation on load ("Missing child element(s). Expected is
    # (prandtlNumber)"), because no migration ever backfilled it. Every project
    # written before that element was added is affected, not just the test
    # fixture.
    for suth in root.findall('.//materials/material/transport/sutherland',
                             namespaces=_nsmap):
        if suth.find('prandtlNumber', namespaces=_nsmap) is None:
            el = etree.SubElement(suth, f'{{{_ns}}}prandtlNumber')
            el.text = '0.7'

    root.set('version', '48')


def _version_48(root: etree.Element, path):
    logger.debug('  Upgrading to v49')

    # v48 -> v49: the v13 Lagrangian cloud framework. Every cloud saved before
    # this version is in the legacy constant/<name>Properties layout, so the
    # discriminator backfills to that and nothing changes behaviour. It is
    # appended LAST on <cloud>, matching the xs:sequence tail; the new
    # per-field <boundaryEntries>/<sourceEntries> are minOccurs=0 and are only
    # written once a cloud actually switches framework, so no backfill is needed
    # for them.
    for cloud in root.findall('.//DPMModels/clouds/cloud', namespaces=_nsmap):
        if cloud.find('framework', namespaces=_nsmap) is None:
            el = etree.SubElement(cloud, f'{{{_ns}}}framework')
            el.text = 'legacyCloudProperties'

    root.set('version', '49')


def _version_49(root: etree.Element, path):
    logger.debug('  Upgrading to v50')

    # v49 -> v50: initialise-from-an-existing-solution. Appended LAST on every
    # region's <initialization>, matching the xs:sequence tail. Empty means
    # "import nothing", so no existing project changes behaviour.
    for init in root.findall('.//regions/region/initialization', namespaces=_nsmap):
        if init.find('importedFields', namespaces=_nsmap) is None:
            el = etree.SubElement(init, f'{{{_ns}}}importedFields')
            etree.SubElement(el, f'{{{_ns}}}sourceDirectory').text = ''
            etree.SubElement(el, f'{{{_ns}}}fields').text = ''

    root.set('version', '50')


def _version_50(root: etree.Element, path):
    logger.debug('  Upgrading to v51')

    # v50 -> v51: the four direct turbulence seeds became xs:string so that
    # "unset" is the empty string. As inputNumberType they were materialised at
    # 0 in every project, which forced 0 to mean "derive" — and made a genuinely
    # zero seed inexpressible for the LES tutorials that want k = 0. Carry the
    # old sentinel across verbatim: a stored 0 meant "derive", and "" is how
    # that is now spelled. Anything non-zero was already an explicit seed and is
    # left exactly as it is.
    for init in root.findall('.//regions/region/initialization/initialValues',
                             namespaces=_nsmap):
        for leaf in ('turbulentKineticEnergy', 'turbulentDissipationRate',
                     'specificDissipationRate', 'modifiedTurbulentViscosity'):
            el = init.find(leaf, namespaces=_nsmap)
            if el is None:
                continue
            try:
                if float((el.text or '').strip() or 0) == 0.0:
                    el.text = ''
            except ValueError:
                pass

    root.set('version', '51')


def _version_51(root: etree.Element, path):
    logger.debug('  Upgrading to v52')

    # v51 -> v52: potentialFlow gained a per-patch override of the potential's
    # boundary type. minOccurs=0 and "no entry" means "follow potentialFoam's
    # own inference", which is exactly what every existing project was doing, so
    # there is nothing to carry across — the element is simply absent.
    root.set('version', '52')


# The v53 xs:sequence order of <premixedXi>, frozen here on purpose: a
# migration must place elements where the schema wanted them AT ITS OWN
# VERSION, so re-reading the live XSD later would silently change what this
# step does. Only the prefix up to the last element v52 could hold is needed.
_PREMIXED_XI_ORDER = (
    'enabled', 'fuel', 'oxidizer', 'equivalenceRatio',
    'xiModel', 'suModel', 'xiEqModel', 'flameSpeedCorrelation', 'sigmaExt',
    'xiEqIn', 'lambdaIn', 'xiEqInstabilityInner', 'suMin',
    'raviPetersenCoeffs', 'xiCoeff', 'xiShapeCoeff', 'uPrimeCoeff',
    'constantSu', 'gulders', 'ignitionSites', 'fields',
)


def _insertInOrder(parent: etree.Element, tag: str, text: str,
                   order: tuple) -> etree.Element:
    """Insert <tag> at its xs:sequence position among the children present.

    Anchoring on one named predecessor is not enough: an older project may not
    have that element either, and appending then puts the new child past the end
    of the sequence. That produces a validation error the generic
    `_backfillRequiredDefaults` cannot parse, so it stops -- and every *other*
    element it would have filled in is left missing too.
    """
    el = etree.Element(f'{{{_ns}}}{tag}')
    el.text = text
    position = order.index(tag)
    for preceding in reversed(order[:position]):
        anchor = parent.find(preceding, namespaces=_nsmap)
        if anchor is not None:
            anchor.addnext(el)
            return el
    parent.insert(0, el)
    return el


def _version_52(root: etree.Element, path):
    logger.debug('  Upgrading to v53')

    # v52 -> v53: constant scattering gained <C>. v13's constantScatter reads
    # BOTH sigma and C as mandatory keywords (constantScatter.C:52-53), so a
    # radiationProperties written without C is a FatalIOError. The element is
    # minOccurs=0 in the schema, which means the generic backfill will not add
    # it — and the radiation dialog's tolerant _dbSet would silently drop the
    # user's value on a project that predates it. Inserted explicitly, by path:
    # <constant> is not a unique tag name (absorptionEmission has one too), so a
    # tag-wide backfill would corrupt the absorption block.
    # v52 -> v53: cavitation gained a <saito> coefficient block. It is
    # minOccurs=0 for a reason: added as REQUIRED it made every existing
    # project fail validation on load -- "Element 'cavitation': Missing child
    # element(s). Expected is ( saito )" -- which aborts the mesh load, so the
    # project opens with no regions at all. A complexType has no XSD default, so
    # the generic _backfillRequiredDefaults cannot supply it either; it is
    # inserted here, in sequence position, with the v13 Saito defaults.
    for cav in root.findall(
            'regions/region/phaseInteractions/massTransfers/massTransfer/cavitation',
            namespaces=_nsmap):
        if cav.find('saito', namespaces=_nsmap) is None:
            el = etree.SubElement(cav, f'{{{_ns}}}saito')
            for tag, text in (('Ca', '0.1'), ('Cv', '1'),
                              ('Cc', '1'), ('alphaNuc', '1e-3')):
                child = etree.SubElement(el, f'{{{_ns}}}{tag}')
                child.text = text

    for sc in root.findall('models/radiationModels/scatter', namespaces=_nsmap):
        const = sc.find('constant', namespaces=_nsmap)
        if const is not None and const.find('C', namespaces=_nsmap) is None:
            _insertInOrder(const, 'C', '0.0', ('sigma', 'C'))
        # The scatter raw dictionary used to be applied whenever it was
        # non-empty, whatever model was selected; it is now applied only when
        # 'expertRaw' IS the model. Select it where a raw dictionary exists, so
        # a project that was relying on the override keeps emitting it.
        raw = sc.find('expertRaw', namespaces=_nsmap)
        model = sc.find('model', namespaces=_nsmap)
        if (raw is not None and (raw.text or '').strip()
                and model is not None and (model.text or '').strip() != 'expertRaw'):
            logger.warning('Scatter raw dictionary was overriding model %r; '
                           'the model is now "expertRaw" so it still applies.',
                           model.text)
            model.text = 'expertRaw'

    # v52 -> v53: drop Zwart-Gerber-Belamri cavitation. v13's cavitationModel
    # table is (Kunz Merkle Saito SchnerrSauer) and there is no Zwart source in
    # the release at all, so any project that selected it aborted the solver at
    # model construction -- it was never a working configuration. Move those to
    # SchnerrSauer, the schema default and the nearest bubble-dynamics model,
    # and say so rather than switching physics quietly.
    for cav in root.findall(
            'regions/region/phaseInteractions/massTransfers/massTransfer/cavitation',
            namespaces=_nsmap):
        model = cav.find('model', namespaces=_nsmap)
        if model is not None and model.text == 'zwartGerberBelamri':
            model.text = 'schnerrSauer'
            logger.warning(
                'Cavitation model Zwart-Gerber-Belamri is not available in '
                'OpenFOAM v13; switched to Schnerr-Sauer. Review its '
                'coefficients before running.')
        zgb = cav.find('zwartGerberBelamri', namespaces=_nsmap)
        if zgb is not None:
            cav.remove(zgb)

    # v52 -> v53: Euler-Euler pair models were stored under OpenFOAM's C++ CLASS
    # names, which are not the names the runtime-selection tables are keyed by.
    # sphericalHeatTransfer.H declares TypeName("spherical"); "Gidaspow" is not
    # registered at all (v13 has the two blends); "dispersedDragModel" is the
    # abstract base. All of them aborted the solver, so remapping cannot break a
    # case that used to run. The pair model tags are plain xs:string in the
    # schema, so this is the only place the old values get corrected.
    # Renames are keyed by the exact tag, not by "any tag ending in Model":
    # 'Gidaspow' is a legitimate v13 type for the kinetic-theory
    # granularViscosityModel/granularConductivityModel, which live under the
    # same pair element, and a value-only rewrite would corrupt them.
    _heatRenames = {
        'sphericalHeatTransfer': 'spherical',
        'nonSphericalHeatTransfer': 'nonSpherical',
        'constantNuHeatTransfer': 'constantNu',
        'timeScaleFilteredHeatTransfer': 'timeScaleFiltered',
    }
    _dragRenames = {
        'Gidaspow': 'GidaspowErgunWenYu',
        'dispersedDragModel': 'SchillerNaumann',
    }
    _pairModelRenames = {
        'heatTransferModel': _heatRenames,
        'heatCorrelationModel': _heatRenames,
        'heatOwnFrameModel': _heatRenames,
        'dragModel': _dragRenames,
        'dragReverseModel': _dragRenames,
    }
    for pair in root.findall(
            'regions/region/phaseInteractions/interactionModels/eulerEuler/pairs/pair',
            namespaces=_nsmap):
        for tag, renames in _pairModelRenames.items():
            el = pair.find(tag, namespaces=_nsmap)
            if el is None:
                continue
            new = renames.get((el.text or '').strip())
            if new:
                logger.warning('Euler pair %s: %s is not an OpenFOAM v13 type '
                               'name; migrated to %s', tag, el.text, new)
                el.text = new

    # v52 -> v53: premixed-Xi model names become v13 TypeNames, and the two
    # concepts the "Su Model" combo used to conflate are split apart.
    #   xiModel/flameWrinklingModel  algebraic -> equilibrium, fixed ->
    #                                uniformConstant (v8 names; v13's XiModel
    #                                table is equilibrium/transport/
    #                                uniformConstant)
    #   suModel                      used to select the XiEq correlation while
    #                                the writer hard-coded laminarFlameSpeed
    #                                model 'unstrained'. The new xiEqModel leaf
    #                                takes over that role, and suModel becomes
    #                                the SuModel it is named after. Carrying the
    #                                old value across the two leaves reproduces
    #                                the previously emitted dictionary exactly.
    #   flameSpeedCorrelation        Gulders -> Gulder (v13 spelling);
    #                                GuldersEGR has no v13 equivalent at all and
    #                                was already being written as 'constant'.
    # The duplicate leaves laminarFlameSpeedModel and flameWrinklingModel are
    # removed here. They always mirrored suModel and xiModel -- the dialog wrote
    # both from one combo -- but only because it wrote both: a project authored
    # any other way set one and left the writer reading the other. Their values
    # are read first so a project that has only the duplicate still carries its
    # meaning across.
    for px in root.findall('models/premixedXi', namespaces=_nsmap):
        def _text(tag):
            el = px.find(tag, namespaces=_nsmap)
            return (el.text or '').strip() if el is not None else ''

        def _drop(tag):
            el = px.find(tag, namespaces=_nsmap)
            if el is not None:
                px.remove(el)

        def _leaf(tag, default):
            if px.find(tag, namespaces=_nsmap) is None:
                _insertInOrder(px, tag, default, _PREMIXED_XI_ORDER)

        # Both old leaves held the XiEq correlation, so either can source it.
        oldSu = _text('suModel') or _text('laminarFlameSpeedModel')
        oldXi = _text('xiModel') or _text('flameWrinklingModel')
        _drop('laminarFlameSpeedModel')
        _drop('flameWrinklingModel')

        _leaf('xiModel', 'equilibrium')
        _leaf('suModel', 'unstrained')
        _leaf('xiEqModel', 'Gulder' if oldSu == 'Gulders' else 'constant')
        _leaf('flameSpeedCorrelation', 'constant')
        _leaf('sigmaExt', '100')
        _leaf('raviPetersenCoeffs', '')

        # suModel is now the SuModel it is named after; the writer used to
        # hard-code 'unstrained' whatever this leaf said, so that is what
        # reproduces the previously emitted dictionary.
        px.find('suModel', namespaces=_nsmap).text = 'unstrained'
        xiRenames = {'algebraic': 'equilibrium', 'fixed': 'uniformConstant'}
        px.find('xiModel', namespaces=_nsmap).text = xiRenames.get(oldXi, oldXi) or 'equilibrium'

        corr = px.find('flameSpeedCorrelation', namespaces=_nsmap)
        if corr is not None:
            old = (corr.text or '').strip()
            if old == 'Gulders':
                corr.text = 'Gulder'
            elif old == 'GuldersEGR':
                corr.text = 'Gulder'
                logger.warning(
                    'Flame speed correlation GuldersEGR does not exist in '
                    'OpenFOAM v13 and was previously written as "constant"; '
                    'switched to Gulder.')

    root.set('version', '53')


def _version_53(root: etree.Element, path):
    logger.debug('  Upgrading to v54')

    # v53 -> v54: two enumeration values are removed from the schema because
    # OpenFOAM v13 has no such thing and nothing in the product ever read them.
    #
    # Removing an enum value is the mirror of the trap that broke every project
    # when <saito> went in as required: a document already holding the removed
    # value stops validating, so the project fails to load and CoreDB reports
    # nothing. Nothing ever WROTE either value -- no writer, no dialog item --
    # so in practice only a hand-edited file can hold one, but the rewrite costs
    # nothing and the failure mode it prevents is silent.
    #
    # diffusionModel=unityLewis: not a v13 name. v13's real unity-Lewis models
    # are unityLewisFourier and unityLewisEddyDiffusivity, which belong to the
    # thermophysicalTransportModel selector and are already chosen correctly by
    # ThermophysicalTransport's explicit-model path. The dialog offers only
    # FickianFourier and MaxwellStefanFourier, which is why FickianFourier --
    # the schema default -- is the right landing place.
    for el in root.findall('models/speciesTransport/diffusionModel',
                           namespaces=_nsmap):
        if el.text == 'unityLewis':
            el.text = 'FickianFourier'
            logger.warning(
                'Species diffusion model "unityLewis" is not an OpenFOAM v13 '
                'name and no writer ever read it; switched to FickianFourier.')

    # workflowType=advancedRawOpenFoam13: no radio offered it, no writer
    # branched on it, and fv_schemes/species_combustion_model_db read the leaf
    # without ever matching this value. `off` is the schema default.
    for el in root.findall('models/speciesCombustionWorkflow/workflowType',
                           namespaces=_nsmap):
        if el.text == 'advancedRawOpenFoam13':
            el.text = 'off'
            logger.warning(
                'Species/combustion workflow "advancedRawOpenFoam13" was never '
                'implemented by any writer; switched to off.')

    root.set('version', '54')


def _version_54(root: etree.Element, path):
    logger.debug('  Upgrading to v55')

    # v54 -> v55: three radiation leaves are removed and two are added, all
    # driven by reading the OpenFOAM v13 constructors rather than the GUI.
    #
    # REMOVED. A document still holding a removed element stops validating, so
    # the project would fail to load with no message -- the same silent class as
    # the <saito> required-element trap. Delete them here.
    #
    #  * fvDOM/writeExplicitIntensityFields -- an OpenFOAM.com keyword. A grep
    #    over the whole Foundation v13 tree finds no read for it, so ticking the
    #    box wrote a line v13 ignored and produced no intensity output.
    #  * absorptionEmission/greyMean/species and
    #    absorptionEmission/wideBand/{bands,species} -- v13 discovers species and
    #    bands by iterating the SUB-DICTIONARIES of the coefficients block
    #    (greyMean.C:76-87, wideBand.C:75-105). A word list and an integer are
    #    not sub-dictionaries, so both models constructed with nothing in them.
    for parent_path, leaf in (
        ('models/radiationModels/fvDOM', 'writeExplicitIntensityFields'),
        ('models/radiationModels/absorptionEmission/greyMean', 'species'),
        ('models/radiationModels/absorptionEmission/wideBand', 'bands'),
        ('models/radiationModels/absorptionEmission/wideBand', 'species'),
    ):
        for parent in root.findall(parent_path, namespaces=_nsmap):
            el = parent.find(leaf, namespaces=_nsmap)
            if el is not None:
                parent.remove(el)
                logger.warning(
                    'Removed radiation leaf %s/%s: OpenFOAM v13 never reads it.',
                    parent_path, leaf)

    # ADDED, as optional elements plus an explicit insert, because a REQUIRED
    # new element stops every existing project from loading.
    #
    # viewFactor::initialise() reads smoothing and constantEmissivity with
    # readBool(coeffs_.lookup(...)) and no default (viewFactor.C:198, :223), and
    # both constructors call initialise(). Without them a viewFactor case aborts
    # with "keyword smoothing is undefined".
    for vf in root.findall('models/radiationModels/viewFactor',
                           namespaces=_nsmap):
        for leaf, default, after in (('smoothing', 'false', 'enabledPatches'),
                                     ('constantEmissivity', 'true', 'smoothing')):
            if vf.find(leaf, namespaces=_nsmap) is not None:
                continue
            el = etree.Element(f'{{{_ns}}}{leaf}')
            el.text = default
            anchor = vf.find(after, namespaces=_nsmap)
            if anchor is not None:
                anchor.addnext(el)
            else:
                vf.insert(0, el)

    root.set('version', '55')


def _version_55(root: etree.Element, path):
    logger.debug('  Upgrading to v56')

    # v55 -> v56 (FF-0040): the `species` discretisation-scheme enumeration
    # gains `vanLeer`. This is a WIDENING, the mirror of _version_53: no
    # document that validated against v55 can violate v56, because every value
    # v55 accepted v56 still accepts. So there is nothing to rewrite and this
    # step only stamps the version -- deliberately, and not by omission.
    #
    # The value was already offered by the combo
    # (`_transportDiscretizationSchemes`) and already emitted by
    # `fv_schemes.py` as `Gauss vanLeer`; only the schema was out of step, and
    # the sibling `scalar` leaf -- same combo, same kind of value -- carried it
    # all along. Choosing it made CoreDB raise ValueError and lost the entire
    # Numerical Conditions page save.
    #
    # No default is inserted for absent <species> elements: the leaf is
    # required with an XSD default and _backfillRequiredDefaults already
    # supplies it, and an XSD `default=` never creates a missing element by
    # itself.
    root.set('version', '56')


def _version_59(root: etree.Element, path):
    logger.debug('  Upgrading to v60')

    # v59 -> v60 (FF-0094): the film viscosity gains the unit it is in.
    #
    # The Film dialog has offered "Dynamic (mu) [Pa·s]" and "Kinematic (nu)
    # [m²/s]" since it was written, and the answer went nowhere: there was no
    # leaf to write it to, so `FilmPhysicalProperties` guessed it back with
    # `if viscosity < 1e-4 and density > 10.0`. That guess is right for water
    # in either unit, which is why it survived, and wrong by the density
    # factor for every viscous liquid entered in kinematic units.
    #
    # The backfill is `kinematic` and not `dynamic`, and the difference is a
    # factor of rho on every existing project. `kinematic` is what the old
    # heuristic did for the overwhelming majority of film projects: the
    # dialog ships 1e-6 as the viscosity and 1000 as the density, so
    # `1e-6 < 1e-4 and 1000 > 10` held and the number was multiplied by rho.
    # The preview label the dialog was built with says so in as many words
    # ("1e-6 m²/s (kinematic nu)"). Choosing `dynamic` here would silently
    # change the emitted `mu` of every project that has ever been saved,
    # which is the fault this entry is about, pointing the other way.
    #
    # A project that really did hold a DYNAMIC viscosity was already being
    # mis-converted before this migration -- that is the defect -- so this
    # pass cannot repair it, and does not pretend to. It preserves today's
    # emitted value for the common case and gives the user a control that
    # now means something for the rest.
    if (m := root.find('models/filmModels/material',
                       namespaces=_nsmap)) is not None:
        if m.find('viscosityUnit', namespaces=_nsmap) is None:
            logger.debug('    Adding filmModels/material/viscosityUnit')
            e = etree.SubElement(m, f'{{{_ns}}}viscosityUnit')
            e.text = 'kinematic'

    root.set('version', '60')


def _version_58(root: etree.Element, path):
    logger.debug('  Upgrading to v59')

    # v58 -> v59 (FF-0070): backfill the standard-state enthalpy of formation.
    #
    # Correcting resources/materials.yaml fixes materials CREATED from now on.
    # It does nothing for a project that already exists, because the value is
    # copied into the project's own material node at the moment the material is
    # added (material_schema._materialXML writes it from the database dict) and
    # is read back from there forever after. Every project authored before
    # 2026-09-18 therefore still holds a zero, and a case generated from it
    # still burns its fuel and releases nothing.
    #
    # There is an older source of the same zero, which this pass also clears:
    # `_version_11` gives every pre-v12 material node this field with a
    # hard-coded 0, because v11 had no such field to carry across. A project
    # that came up through that migration has never held anything else.
    #
    # THE TABLE IS FROZEN, not read from the shipped database. A migration has
    # to produce the same result in five years as it does today; reading the
    # live YAML would make this step mean whatever that file happens to say when
    # it runs, which is not a migration but a re-seed. The numbers are the ones
    # materials.yaml shipped at v59, each one a molar enthalpy of formation at
    # 298.15 K divided by the molecular weight that file ships beside it.
    #
    # Only a node that reads EXACTLY zero is touched. A user who typed a value
    # in the material dialog gets to keep it -- overwriting that would be the
    # same silent substitution in the other direction. Materials whose correct
    # value IS zero (an element in its reference state) are rewritten to zero,
    # which is a no-op by construction and is left in the table so the table
    # reads as the whole shipped set rather than a subset somebody curated.
    backfill = {
        ('air', 'gas'): '0',
        ('argon', 'gas'): '0',
        ('helium', 'gas'): '0',
        ('hydrogen', 'gas'): '0',
        ('nitrogen', 'gas'): '0',
        ('oxygen', 'gas'): '0',
        ('carbonDioxide', 'gas'): '-8941377.0',
        ('carbonMonoxide', 'gas'): '-3946006.2',
        ('methane', 'gas'): '-4666832.9',
        ('waterVapor', 'gas'): '-13423367.9',
        ('benzene', 'liquid'): '627320.4',
        ('ethanol', 'liquid'): '-6027828.4',
        ('methanol', 'liquid'): '-7440699.1',
        ('kerosene', 'liquid'): '-2071176.5',
        ('mercury', 'liquid'): '0',
        ('moltenSteel', 'liquid'): '0',
        ('waterLiquid', 'liquid'): '-15865958.4',
        ('aluminum', 'solid'): '0',
        ('C', 'solid'): '0',
        ('CaCO3', 'solid'): '-12065503.0',
        ('ash', 'solid'): '0',
        ('concrete', 'solid'): '0',
        ('copper', 'solid'): '0',
        ('steel', 'solid'): '0',
    }

    for materialNode in root.findall('materials/material', namespaces=_nsmap):
        nameNode = materialNode.find('name', namespaces=_nsmap)
        phaseNode = materialNode.find('phase', namespaces=_nsmap)
        hfNode = materialNode.find('standardStateEnthalpy', namespaces=_nsmap)
        if nameNode is None or phaseNode is None or hfNode is None:
            continue

        # The name is what the user sees and may have renamed, so a miss here is
        # normal and silent: a renamed or user-defined material simply keeps
        # whatever it holds.
        value = backfill.get((nameNode.text, phaseNode.text))
        if value is None:
            continue

        try:
            current = float(hfNode.text)
        except (TypeError, ValueError):
            continue

        if current != 0.0:
            continue  # the user entered something; it is theirs

        # Compare as NUMBERS, not as text. A node already holding the right
        # value in a different spelling (`0.0` where the table says `0`, which
        # is what the shipped default carries for air) must be left exactly as
        # it is: a migration that edits a document it has nothing to change in
        # is not a no-op, and things downstream are entitled to rely on it
        # being one.
        if current == float(value):
            continue

        logger.debug('    %s: standardStateEnthalpy %s -> %s',
                     nameNode.text, hfNode.text, value)
        hfNode.text = value

    root.set('version', '59')


def _version_57(root: etree.Element, path):
    logger.debug('  Upgrading to v58')

    # v57 -> v58 (FF-0107): `<multiphaseModels>/formulation` is deleted.
    #
    # It was written by a combo on Models > Multiphase, read back by the same
    # combo, and consumed by nothing. The choice it appeared to offer --
    # explicit versus semi-implicit MULES advection -- is decided by
    # /numericalConditions/multiphase/useSemiImplicitMules, which
    # fv_solution.py turns into MULESCorr, and v13's
    # twoPhaseSolver::alphaSolve branches on that flag between an implicit
    # alpha1 matrix and MULES::explicitSolve. A project could hold `explicit`
    # here and `MULESCorr yes` in its generated fvSolution at the same time.
    #
    # The value is DROPPED, not carried across to useSemiImplicitMules. It
    # never had an effect, so dropping it leaves every existing project
    # generating exactly the case it generated yesterday. Transferring it
    # would silently change the advection scheme of any project whose two
    # controls disagreed -- which is every project that ever touched this
    # combo, and is the same class of silent substitution this entry exists
    # to remove. What the user now sees on Numerical Conditions is what the
    # case has always done.
    # MRMP / FF-0841: the old /models/multiphaseModels element is gone (per region now); the formulation
    # leaf it carried is not in the per-region element either. Lines kept so register citations land.
    #
    #

    root.set('version', '58')


def _version_56(root: etree.Element, path):
    logger.debug('  Upgrading to v57')

    # v56 -> v57 (FF-0042, correction 2): the two single-step combustion models
    # the GUI offers without a schema home get one, and `semiImplicit` gets a
    # home for all three.
    #
    # `CombustionProperties.set_model` was reading
    # `/models/combustionModels/diffusion/{C,oxidant}` and eight
    # `/models/combustionModels/fsd/...` leaves that `foamflow.cfg.xsd` never
    # declared. Every one of those reads raised and fell through to a default
    # written beside it in the writer, so the coefficients were literals with a
    # `getValue` in front of them -- and `diffusion/semiImplicit` was a bare
    # literal `'no'` with nothing in front of it at all.
    #
    # Everything added here is OPTIONAL in the schema, so a v56 document is
    # already valid against v57 and nothing below can make a project fail to
    # load. The elements are inserted anyway because CoreDB.setValue writes to
    # an element that EXISTS: without them the new controls would have nowhere
    # to save to in a project created before today.
    ADDED = (
        ('infinitelyFastChemistry', (('semiImplicit', 'false'),)),
        ('diffusion', (('C', '1.0'), ('oxidant', 'O2'),
                       ('semiImplicit', 'false'))),
        ('fsd', (('Cv', '0.5'), ('ftVarMin', '1e-8'),
                 ('semiImplicit', 'false'), ('fuel', 'CH4'),
                 ('relaxation', (('C', '1.0'), ('alpha', '1.0'))),
                 ('omega0', '1.0'), ('eta', '-1.0'),
                 ('sigmaExt', '1e6'), ('omegaMin', '1e-4'))),
    )

    def _fill(parent, spec):
        for name, value in spec:
            el = parent.find(name, namespaces=_nsmap)
            if el is None:
                el = etree.SubElement(parent, f'{{{_ns}}}{name}')
                if isinstance(value, str):
                    el.text = value
            if not isinstance(value, str):
                _fill(el, value)

    for models in root.findall('models/combustionModels', namespaces=_nsmap):
        for container, spec in ADDED:
            el = models.find(container, namespaces=_nsmap)
            if el is None:
                el = etree.SubElement(models, f'{{{_ns}}}{container}')
            _fill(el, spec)

    root.set('version', '57')


# The tail of `transport`'s xs:sequence, in declaration order. `_version_60`
# inserts by POSITION rather than appending: all six non-Newtonian blocks are
# minOccurs="0", so any of them may be absent, and a block appended after one
# that the sequence declares later makes the document stop validating. The
# only reason this is not theoretical is that it costs six lines to rule out.
_transportOrder = ['specification', 'viscosity', 'thermalConductivity',
                   'polynomial', 'sutherland', 'cross', 'herschelBulkley',
                   'carreau', 'nonNewtonianPowerLaw', 'casson',
                   'strainRateFunction']


def _insertTransportBlock(parent, xml):
    e = etree.fromstring(xml)
    rank = _transportOrder.index(etree.QName(e).localname)

    at = len(parent)
    for i, child in enumerate(parent):
        if not isinstance(child.tag, str):   # a comment or a PI, not an element
            continue
        name = etree.QName(child).localname
        if name in _transportOrder and _transportOrder.index(name) > rank:
            at = i
            break

    parent.insert(at, e)


def _version_60(root: etree.Element, path):
    logger.debug('  Upgrading to v61')

    # v60 -> v61: `casson` and `strainRateFunction` were added to the schema
    # and to `material_schema.py`, and to no migration. Both are minOccurs="0",
    # so an upgraded project stays perfectly valid without them and nothing
    # complains -- right up until the Materials dialog opens one of the two new
    # editors, whose `_load(None)` reads the saved element in its CONSTRUCTOR.
    # The lookup raises, the raise escapes before the dialog exists, and the
    # user gets no window and no message.
    #
    # `_backfillRequiredDefaults` cannot reach these: it drives off the
    # validator's "Missing child element(s)" report, and an element the schema
    # permits to be absent never makes the document invalid in the first place.
    #
    # Only liquids, matching `_version_7` and `material_schema._transportXML`:
    # the non-Newtonian laws are offered for liquid phases only, and a gas or
    # solid material carrying them would be a block no editor can reach.
    # Defaults are `material_schema.CassonViscosity` and
    # `StrainRateFunctionViscosity` verbatim -- the blood specification v13
    # documents in Casson.H, and a two-point table rather than a constant,
    # because a constant nu is simply a Newtonian fluid.
    for p in root.findall('materials/material/transport', namespaces=_nsmap):
        phase = p.find('../phase', namespaces=_nsmap)
        if phase is None or phase.text != 'liquid':
            continue

        if p.find('casson', namespaces=_nsmap) is None:
            logger.debug(f'    Adding "casson" to {p}')

            _insertTransportBlock(
                p,
                '<casson xmlns="https://foamflow.org">'
                '   <m>3.934986e-6</m>'
                '   <tau0>2.9032e-6</tau0>'
                '   <minimumViscosity>3.9047e-6</minimumViscosity>'
                '   <maximumViscosity>13.3333e-6</maximumViscosity>'
                '</casson>')

        if p.find('strainRateFunction', namespaces=_nsmap) is None:
            logger.debug(f'    Adding "strainRateFunction" to {p}')

            _insertTransportBlock(
                p,
                '<strainRateFunction xmlns="https://foamflow.org">'
                '   <function>'
                '      <type>table</type>'
                '      <constant>1e-06</constant>'
                '      <table>'
                '         <row><t>0</t><v>1e-05</v></row>'
                '         <row><t>100</t><v>1e-06</v></row>'
                '      </table>'
                '   </function>'
                '</strainRateFunction>')

    root.set('version', '61')


def _version_61(root: etree.Element, path):
    logger.debug('  Upgrading to v62')

    # v61 -> v62 (FF-0057): the `species` discretisation-scheme enumeration
    # gains `limitedLinear`, the bounded scheme the reference flames put on
    # div(phi,Yi_h). A WIDENING, like _version_55: every document valid
    # against v61 is valid against v62, so there is nothing to rewrite and
    # this step only stamps the version -- deliberately, not by omission.
    root.set('version', '62')


def _version_62(root: etree.Element, path):
    logger.debug('  Upgrading to v63')

    # v62 -> v63 (FF-P006 b10-8): a moving wall gains `mrfZone`, the MRF cell
    # zone an mrfNoSlip wall is stationary in. v13 MRFPatchField::MRFzone
    # resolves the zone by MRFZoneName, and without it only when the region has
    # exactly one MRF zone ("MRFZoneName not specified" otherwise), so a region
    # with two or more could not use mrfNoSlip at all. The element is required,
    # so every existing wall gets it, empty: a project that had one MRF zone
    # keeps writing exactly what it wrote before.
    for p in root.findall('regions/region/boundaryConditions/boundaryCondition/wall/velocity/wallMotion/movingWall',
                          namespaces=_nsmap):
        if p.find('mrfZone', namespaces=_nsmap) is None:
            logger.debug(f'    Adding "mrfZone" to {p}')
            etree.SubElement(p, f'{{{_ns}}}mrfZone')

    root.set('version', '63')


_fTable = [
    None,
    _version_1,
    _version_2,
    _version_3,
    _version_4,
    _version_5,
    _version_6,
    _version_7,
    _version_8,
    _version_9,
    _version_10,
    _version_11,
    _version_12,
    _version_13,
    _version_14,
    _version_15,
    _version_16,
    _version_17,
    _version_18,
    _version_19,
    _version_20,
    _version_21,
    _version_22,
    _version_23,
    _version_24,
    _version_25,
    _version_26,
    _version_27,
    _version_28,
    _version_29,
    _version_30,
    _version_31,
    _version_32,
    _version_33,
    _version_34,
    _version_35,
    _version_36,
    _version_37,
    _version_38,
    _version_39,
    _version_40,
    _version_41,
    _version_42,
    _version_43,
    _version_44,
    _version_45,
    _version_46,
    _version_47,
    _version_48,
    _version_49,
    _version_50,
    _version_51,
    _version_52,
    _version_53,
    _version_54,
    _version_55,
    _version_56,
    _version_57,
    _version_58,
    _version_59,
    _version_60,
    _version_61,
    _version_62
]

currentVersion = int(etree.parse(resource.file('configurations/foamflow.cfg.xsd')).getroot().get('version'))


def _backfillRequiredDefaults(root: etree.Element, rounds: int = 40) -> int:
    """Insert required elements a saved project predates, using their XSD default.

    Every time a REQUIRED element with a default is added to the schema, every
    project saved before it fails validation on load — and the only way that has
    been handled is a hand-written backfill per element, which is routinely
    forgotten (`sutherland/prandtlNumber`, `flowRate/meanVelocity`). This closes
    the gap generically: validate, read the one element the schema says is
    missing, insert it with its declared default, repeat.

    Only elements the schema gives a DEFAULT are inserted — anything else has no
    safe value to invent, and is left to fail loudly as before. Returns how many
    were added.
    """
    added = 0
    for _ in range(rounds):
        if _xsd().validate(etree.ElementTree(root)):
            break
        message = str(_xsd().error_log.last_error or '')
        m = re.search(r"Element '\{[^}]*\}([\w.-]+)': Missing child element\(s\)\."
                      r"\s*Expected is \( \{[^}]*\}([\w.-]+) \)", message)
        if not m:
            break
        parentTag, childTag = m.group(1), m.group(2)
        default = _xsdDefault(parentTag, childTag)
        if default is None:
            break
        grew = False
        for parent in root.iter(f'{{{_ns}}}{parentTag}'):
            if parent.find(childTag, namespaces=_nsmap) is None:
                el = etree.SubElement(parent, f'{{{_ns}}}{childTag}')
                el.text = default
                added += 1
                grew = True
        if not grew:
            break
    if added:
        logger.debug('Backfilled %d schema-required element(s) with their defaults', added)
    return added


def _xsd():
    global _xsdSchema
    if _xsdSchema is None:
        _xsdSchema = etree.XMLSchema(
            etree.parse(resource.file('configurations/foamflow.cfg.xsd')))
    return _xsdSchema


_xsdSchema = None
_xsdTree = None


def _xsdDefault(parentTag: str, childTag: str):
    """The `default` the XSD declares for <parentTag><childTag>, or None."""
    global _xsdTree
    if _xsdTree is None:
        _xsdTree = etree.parse(resource.file('configurations/foamflow.cfg.xsd'))
    xs = 'http://www.w3.org/2001/XMLSchema'
    for parent in _xsdTree.iter(f'{{{xs}}}element'):
        if parent.get('name') != parentTag:
            continue
        for child in parent.iter(f'{{{xs}}}element'):
            if child.get('name') == childTag and child.get('default') is not None:
                return child.get('default')
    # Named complexTypes declare their children the same way, just not under a
    # matching <xs:element name=parentTag>.
    for child in _xsdTree.iter(f'{{{xs}}}element'):
        if child.get('name') == childTag and child.get('default') is not None:
            return child.get('default')
    return None


def migrate(root: etree.Element, path):
    version = int(root.get('version'))
    logger.debug(f'Migrating from v{version} to v{currentVersion}')

    if version == currentVersion:
        logger.debug('Migration not necessary')
        _dropRetiredLeaves(root)
        _dropRemovedLeaves(root)
        _repairBaffleWorkflowOrder(root)
        _dropRemovedOptionValues(root); _clearAxisLimitAngle(root); _renameKIWallBoiling(root)  # FA-RB-004, FA-RW1-1
        _dropRetiredLeaves(root)
        _dropWithdrawnLeaves(root)
        _backfillOptionalLeaves(root)
        return _clampToDeclaredBounds(root)
    elif version > currentVersion:
        logger.debug(f'Invalid version {version}(Latest {currentVersion})')
        raise IndexError
    else:
        import copy
        backup = copy.deepcopy(root)
        try:
            for i in range(version, currentVersion):
                if i < len(_fTable) and _fTable[i] is not None:
                    _fTable[i](root, path)
        except Exception as e:
            logger.exception(f"Migration failed at step {i}: {e}. Rolling back configuration state.")
            root.attrib.clear()
            for k, v in backup.attrib.items():
                root.set(k, v)
            for child in list(root):
                root.remove(child)
            for child in list(backup):
                root.append(child)
            root.text = backup.text
            root.tail = backup.tail
            raise e

        _dropWithdrawnLeaves(root)
        _dropRemovedLeaves(root)
        _dropRetiredLeaves(root)  # before the required backfill: a retired leaf stops its validation walk
        _backfillRequiredDefaults(root)
        _repairBaffleWorkflowOrder(root)
        _dropRemovedOptionValues(root); _clearAxisLimitAngle(root); _renameKIWallBoiling(root)  # FA-RB-004, FA-RW1-1
        _backfillOptionalLeaves(root)
        _clampToDeclaredBounds(root)


_BOUND_FACET_ERRORS = ('SCHEMAV_CVC_MININCLUSIVE_VALID',
                       'SCHEMAV_CVC_MAXINCLUSIVE_VALID')


def _clampToDeclaredBounds(root: etree.Element) -> etree.Element:
    """FF-0012. Bring a value outside its leaf's declared range to the bound.

    Ranges the GUI controls always displayed are now declared on the leaves,
    and `load()` runs `assertValid` after this module. A project saved while
    nothing enforced them (a negative solver tolerance, a Poisson's ratio of
    0.7) would otherwise refuse to open at all -- including one already at
    the current version, which `migrate()` returns early for. Only
    min/maxInclusive facet errors are touched; any other invalidity is left
    for `assertValid` to report as before.
    """
    schema = _xsd()
    tree = root.getroottree()
    for _ in range(3):
        if schema.validate(tree):
            break
        clamped = 0
        for entry in schema.error_log:
            if entry.type_name not in _BOUND_FACET_ERRORS:
                continue
            bound = re.search(r"allowed \('([^']*)'\)", entry.message)
            found = tree.xpath(entry.path)
            if bound is None or len(found) != 1:
                continue
            element = found[0]
            logger.warning(f'{tree.getpath(element)}: {element.text!r} is '
                           f'outside its declared range; set to '
                           f'{bound.group(1)}')
            element.text = bound.group(1)
            clamped += 1
        if clamped == 0:
            break
    return root

# --------------------------------------------------------------------------- #
# v63 -> v64 (Wave 4 S-SCHEMA, one integrator commit for every package's leaf).
# Appended at the end of the module, after every line the register cites, and
# put into the table here rather than in the `_fTable` literal above, so that
# no cited line moves (FF-H712).
# --------------------------------------------------------------------------- #
def _version_63(root: etree.Element, path):
    logger.debug('  Upgrading to v64')

    # v63 -> v64 (Wave 4, API_CONTRACTS S-SCHEMA): two OPTIONAL additions.
    # * typed monitors (force/point/surface/volume) gain `enabled`
    #   (minOccurs 0, default true): an absent leaf IS enabled, which is what
    #   every v63 monitor was -- the controlDict wrote all of them;
    # * `/expressions` gains typed `function` children (user functions,
    #   EXPRESSION_CONTRACTS E1) beside the unchanged lax `expression` ones.
    # Every document valid against v63 is valid against v64, so nothing is
    # rewritten: this step only stamps the version -- deliberately, not by
    # omission (the `_version_55` / `_version_61` widening precedent).
    root.set('version', '64')


_fTable.append(_version_63)


# --------------------------------------------------------------------------- #
# v64 -> v65 (R2-fix5 INIT, GG-199 / GG-648). Appended at the end of the
# module and put into the table here, so that no cited line moves (FF-H712).
# --------------------------------------------------------------------------- #
def _version_64(root: etree.Element, path):
    logger.debug('  Upgrading to v65')

    # v64 -> v65: an Initialization section gains `faceOnly` (GG-199): true
    # makes setFields set only the boundary faces the section's shape selects
    # (zoneType face, no cell zone), as ballValve does for its inlet.
    # It is declared straight after overrideBoundaryValue and BEFORE the
    # append-on-demand scalarFields, so the leaf is inserted there for every
    # existing section, `false`: a v64 project writes exactly what it wrote.
    # The region's new optional `atmBoundaryLayer` block (GG-648) needs no
    # rewriting; absent means the setAtmBoundaryLayer step is off.
    _backfillFaceOnly(root)

    root.set('version', '65')


_fTable.append(_version_64)


# --------------------------------------------------------------------------- #
# v65 -> v66 (R2-fix5 KXF, MA-016). Appended at the end of the module and put
# into the table here, so that no cited line moves (FF-H712).
# --------------------------------------------------------------------------- #
def _version_65(root: etree.Element, path):
    logger.debug('  Upgrading to v66')

    # v65 -> v66: a phase material's <stressModel> gains an optional
    # <turbulenceModel> (per-phase RAS/LES under incompressibleVoF
    # twoPhaseTransport). Absent means laminar, which is what every v65 phase
    # was, so every document valid against v65 is valid against v66 and nothing
    # is rewritten: this step only stamps the version -- deliberately, not by
    # omission (the `_version_63` precedent).
    root.set('version', '66')


_fTable.append(_version_65)


def _backfillFaceOnly(root: etree.Element):
    """v64 -> v65's `faceOnly` backfill, shared with `_version_66` (a project
    foamflow-v1 saved at ITS v65 enters the chain at 65 and skips `_version_64`).
    Idempotent: a section that has the leaf is left alone."""
    for sec in root.findall('regions/region/initialization/advanced/sections/section', namespaces=_nsmap):
        if sec.find('faceOnly', namespaces=_nsmap) is not None:
            continue
        leaf = etree.Element(f'{{{_ns}}}faceOnly')
        leaf.text = 'false'
        anchor = sec.find('overrideBoundaryValue', namespaces=_nsmap)
        if anchor is not None:
            anchor.addnext(leaf)
        else:
            nxt = sec.find('scalarFields', namespaces=_nsmap)
            if nxt is not None:
                nxt.addprevious(leaf)
            else:
                sec.append(leaf)
        logger.debug(f'    Adding "faceOnly" to {sec}')


# --------------------------------------------------------------------------- #
# v66 -> v67 (moving-body remeshing, merged from foamflow-v1). foamflow-v1 had
# numbered this schema work v63 -> v64 (case-wide `remesh`) and v64 -> v65
# (per-region `remesh`), which collide with r2fix's own v63..v65 steps, so both
# are carried here, after r2fix's, as one idempotent step. Appended at the end
# of the module so that no cited line moves (FF-H712).
#
# A project saved by foamflow-v1 at ITS v64/v65 already holds these elements but
# is stamped 64/65 and so runs r2fix's v64 -> v65 and v65 -> v66 first (both
# harmless to it); this step must therefore never assume the elements are absent
# and never replace one that is present (it may carry the user's settings).
# --------------------------------------------------------------------------- #
def _remeshDefaults():
    return etree.fromstring(f'''
        <remesh xmlns="{_ns}">
            <formulation>off</formulation>
            <zones>
                <extraProtectedRings>2</extraProtectedRings>
                <minBufferCells>6</minBufferCells>
                <displacementSafety>2.0</displacementSafety>
                <predictedDisplacement>0.0</predictedDisplacement>
                <clearanceFactor>2.0</clearanceFactor>
                <minBodyGapFactor>4.0</minBodyGapFactor>
                <maxInterfaceNormalTurnDeg>60.0</maxInterfaceNormalTurnDeg>
                <layerAspectMin>3.0</layerAspectMin>
                <layerGrowthTol>0.35</layerGrowthTol>
            </zones>
            <trigger>
                <checkIntervalSteps>10</checkIntervalSteps>
                <maxNonOrthogonality>65.0</maxNonOrthogonality>
                <maxSkewness>4.0</maxSkewness>
                <minVolumeRatio>0.2</minVolumeRatio>
                <lookAheadSteps>5</lookAheadSteps>
            </trigger>
            <recovery>
                <maxCandidatesPerEvent>4</maxCandidatesPerEvent>
                <maxWindowGrowth>3.0</maxWindowGrowth>
                <maxDtHalvings>3</maxDtHalvings>
            </recovery>
            <mappingMethod>conservative</mappingMethod>
            <keepHistory>false</keepHistory>
            <uRef>0.0</uRef>
            <backendOverride/>
        </remesh>
    ''')


def _version_66(root: etree.Element, path):
    logger.debug('  Upgrading to v67')

    # v66 -> v67: dynamicMesh gains `remesh` (formulation `off` + default
    # parameters: the writer emits no remeshDict and no pointZones, so nothing
    # an existing case writes changes), inserted before `regionMotions` as the
    # schema declares; and each moving regionMotion gets its own copy of the
    # case-wide settings (foamflow-v1's per-region step), so an existing project
    # writes exactly what it wrote before.
    _backfillFaceOnly(root)    # a foamflow-v1 file stamped 65 never ran _version_64
    dm = root.find('dynamicMesh', namespaces=_nsmap)
    if dm is not None:
        regionMotions = dm.find('regionMotions', namespaces=_nsmap)
        if dm.find('remesh', namespaces=_nsmap) is None:
            remesh = _remeshDefaults()
            if regionMotions is not None:
                regionMotions.addprevious(remesh)
            else:
                dm.append(remesh)
        globalRemesh = dm.find('remesh', namespaces=_nsmap)
        if regionMotions is not None:
            for rm in regionMotions.findall('regionMotion', namespaces=_nsmap):
                if rm.find('remesh', namespaces=_nsmap) is not None:
                    continue
                moving = (rm.get('enabled') == 'true'
                          and ((rm.findtext('motionType', namespaces=_nsmap) or 'none') != 'none'
                               or (rm.findtext('moverType', namespaces=_nsmap) or 'none') != 'none'))
                if moving:
                    rm.append(etree.fromstring(etree.tostring(globalRemesh)))

    root.set('version', '67')


_fTable.append(_version_66)



# --------------------------------------------------------------------------- #
# v67 -> v68 (R2 fix6 FG). Appended at the end of the module so that no cited
# line moves (FF-H712).
# --------------------------------------------------------------------------- #
def _version_67(root: etree.Element, path):
    logger.debug('  Upgrading to v68')

    # AUD-104: patchFlowRateInjection gains `parcelConcentration`
    # (PatchFlowRateInjection.C:74-76), a scalar of its own. Until now the one
    # `numberDensity` value was written twice, as the concentration/volumeRatio
    # ratio (.C:46-72) and as parcelConcentration. `numberDensity` stays and is
    # now the ratio; the new leaf takes its text, so a stored project writes
    # exactly what it wrote. Present leaves are never replaced (idempotent).
    for pfr in root.iter(f'{{{_ns}}}patchFlowRateInjection'):
        if pfr.find('parcelConcentration', namespaces=_nsmap) is not None:
            continue
        nd = pfr.find('numberDensity', namespaces=_nsmap)
        leaf = etree.Element(f'{{{_ns}}}parcelConcentration')
        leaf.text = (nd.text if nd is not None and (nd.text or '').strip() else '1')
        for name in ('ratioKind', 'rhoName', 'phiName', 'flowRateProfile', 'numberDensity'):
            anchor = pfr.find(name, namespaces=_nsmap)
            if anchor is not None:
                anchor.addnext(leaf)
                break
        else:
            pfr.append(leaf)
        logger.debug('    Adding "parcelConcentration" to %s', pfr)

    # FE: the volume source's default cell zone was the literal "volumeSource"
    # (the old cell_zone.xml template and the XSD default), a zone no mesh has;
    # the default is now "all" (generatedCellZone.C:98-107). A stored literal is
    # rewritten only where the region has no cell zone really named
    # volumeSource, where it would be a deliberate choice.
    for region in root.findall('regions/region', namespaces=_nsmap):
        zone_names = {(e.text or '').strip()
                      for e in region.findall('cellZones/cellZone/name', namespaces=_nsmap)}
        if 'volumeSource' in zone_names:
            continue
        for e in region.findall('cellZones/cellZone/fvModels/volumeSource/cellZone', namespaces=_nsmap):
            if (e.text or '').strip() == 'volumeSource':
                e.text = 'all'

    root.set('version', '68')


_fTable.append(_version_67)



# --------------------------------------------------------------------------- #
# v68 -> v69 (remesh wave 5 merge). Appended at the end of the module so that no
# cited line moves (FF-H712).
# --------------------------------------------------------------------------- #
def _version_68(root: etree.Element, path):
    logger.debug('  Upgrading to v69')

    # v68 -> v69: every `remesh` (the case-wide one and each region's) gains the
    # sizing, layers, contact, transfer (compressible) and run groups the
    # Dynamic Mesh page now exposes, and `recovery` gains maxExtraRings (rings
    # added to the window when the mesher refuses its input). Each element is added with the value the
    # remesh driver used before the setting existed, so an existing project
    # writes the same mesh and only gains the new keys in system/remeshDict.
    defaults = etree.fromstring(f'''
        <defaults xmlns="{_ns}">
            <sizing>
                <keepInteriorRefinement>true</keepInteriorRefinement>
                <gapCells>3</gapCells>
                <maxLayerSizeJump>4.0</maxLayerSizeJump>
                <backgroundCellSize>0.0</backgroundCellSize>
                <interfaceLevels>0</interfaceLevels>
                <featureExtraLevels>1</featureExtraLevels>
                <interfaceCornersOnly>false</interfaceCornersOnly>
                <windowReleaseDistance>3.0</windowReleaseDistance>
                <windowReleaseHysteresis>0.25</windowReleaseHysteresis>
            </sizing>
            <layers>
                <keepWallLayers>true</keepWallLayers>
                <rebuildBodyLayers>false</rebuildBodyLayers>
                <bodyLayerCount>0</bodyLayerCount>
                <bodyLayerFirstThickness>0.0</bodyLayerFirstThickness>
                <bodyLayerExpansion>0.0</bodyLayerExpansion>
            </layers>
            <contact>
                <adaptiveNarrowing>true</adaptiveNarrowing>
                <minProtectedRings>0</minProtectedRings>
                <minBufferCellsFloor>3</minBufferCellsFloor>
                <contactGapCells>1.0</contactGapCells>
            </contact>
            <transfer>
                <compressibleTransfer>auto</compressibleTransfer>
                <gasConstant>0.0</gasConstant>
                <cv>0.0</cv>
                <volumePolicy>preserveConstants</volumePolicy>
                <transferOrder>first</transferOrder>
                <dtAfterEvent>off</dtAfterEvent>
                <fluxTransfer>false</fluxTransfer>
            </transfer>
            <recovery>
                <maxExtraRings>2</maxExtraRings>
                <maxContinuityError>1e-05</maxContinuityError>
            </recovery>
            <run>
                <runMode>full</runMode>
                <archiveOldTimes>true</archiveOldTimes>
                <keepTimes>3</keepTimes>
                <checkMeshEveryStep>false</checkMeshEveryStep>
                <maxTotalCells>0</maxTotalCells>
            </run>
            <storage>
                <archiveMode>rename</archiveMode>
                <archiveDir></archiveDir>
                <diskBudgetGB>0.0</diskBudgetGB>
                <diskFreeFloorGB>0.0</diskFreeFloorGB>
                <checkpointsKept>2</checkpointsKept>
                <compressOldCheckpoints>false</compressOldCheckpoints>
            </storage>
            <quality>
                <postSnapSmoothing>true</postSnapSmoothing>
                <smoothSkew>3.0</smoothSkew>
                <lastResortWindow>true</lastResortWindow>
            </quality>
            <acceptance>
                <nonOrthoTarget>65.0</nonOrthoTarget>
                <nonOrthoFail>70.0</nonOrthoFail>
                <maxSkewness>4.0</maxSkewness>
                <maxAspectRatio>1000.0</maxAspectRatio>
                <interfaceCoverageMin>99.5</interfaceCoverageMin>
                <conservationRelative>0.001</conservationRelative>
                <volumeTolerance>0.1</volumeTolerance>
                <maxCumulativeDrift>0.2</maxCumulativeDrift>
                <rejectOnTransferWarning>true</rejectOnTransferWarning>
                <rejectOnMissingContinuity>true</rejectOnMissingContinuity>
            </acceptance>
            <morph>
                <morphPredictive>true</morphPredictive>
                <morphMaxStrain>0.75</morphMaxStrain>
                <morphQuadraticLookAhead>true</morphQuadraticLookAhead>
            </morph>
            <contactModel>
                <enabled>false</enabled>
                <restitution>0.5</restitution>
                <contactDistance>0.0</contactDistance>
                <contactTime>0.0</contactTime>
                <stiffness>0.0</stiffness>
                <lubrication>none</lubrication>
                <resolvedGapCells>3.0</resolvedGapCells>
                <wall></wall>
            </contactModel>
        </defaults>
    ''')
    for remesh in root.findall('dynamicMesh//remesh', namespaces=_nsmap):
        for group in defaults:
            existing = remesh.find(group.tag)
            if existing is None:
                remesh.append(etree.fromstring(etree.tostring(group)))
                continue
            for child in group:                      # a group that exists keeps its values
                if existing.find(child.tag) is None:
                    existing.append(etree.fromstring(etree.tostring(child)))

    root.set('version', '69')


_fTable.append(_version_68)



# --------------------------------------------------------------------------- #
# v69 -> v70 (material library integration, 06_INTEGRATION_PLAN.md section 6).
# Appended at the end of the module so that no cited line moves (FF-H712).
# --------------------------------------------------------------------------- #
def _version_69(root: etree.Element, path):
    logger.debug('  Upgrading to v70')

    # v69 -> v70 is a widening: density, specificHeat and transport
    # specifications gain the value `table` (rhoTabulated / hTabulated /
    # tabulated transport read from <material>/tabulated). No stored project
    # holds it, so nothing is rewritten; only the version stamp moves.
    root.set('version', '70')


_fTable.append(_version_69)



# --------------------------------------------------------------------------- #
# v70 -> v71 (Add to case, 06_INTEGRATION_PLAN.md section 3). Appended at the
# end of the module so that no cited line moves (FF-H712).
# --------------------------------------------------------------------------- #
def _version_70(root: etree.Element, path):
    logger.debug('  Upgrading to v71')

    # v70 -> v71 is a widening: <material> gains the optional <libraryOrigin>
    # (library id, source, version, entry sha256, models, references, grade,
    # modified). No stored project holds it; only the version stamp moves.
    root.set('version', '71')


_fTable.append(_version_70)



# --------------------------------------------------------------------------- #
# v71 -> v72 (solidification & melting, SOLIDIFICATION_MELTING_PLAN s4).
# Appended at the end of the module so that no cited line moves (FF-H712).
# --------------------------------------------------------------------------- #
def _version_71(root: etree.Element, path):
    logger.debug('  Upgrading to v72')

    # v71 -> v72 is a widening: <models> gains the optional
    # <phaseChange>/<solidificationMelting>/<entry> (the dedicated
    # solidification & melting state). A stored project has none, which means
    # "no dedicated entry": a hand-written `kind: solidificationMelting` YAML
    # entry under fvModels/additionalModels is left exactly as it is (it is
    # promoted only on the user's word, SOLIDIFICATION_MELTING_PLAN s3). Only
    # the version stamp moves.
    root.set('version', '72')


_fTable.append(_version_71)



# --------------------------------------------------------------------------- #
# A5-01. Optional leaves a stored project predates.
# --------------------------------------------------------------------------- #
_defaultConfigRoot = None


def _defaultConfig():
    global _defaultConfigRoot
    if _defaultConfigRoot is None:
        _defaultConfigRoot = etree.parse(
            resource.file('configurations/foamflow.cfg.xml')).getroot()
    return _defaultConfigRoot


# Leaves taken out of the schema because nothing writes them to the case
# (user rule 2026-11-14: a removed stored value is dropped by migration).
# Paths from the document root, '/'-separated local names. Runs on every open,
# like _backfillOptionalLeaves, so it needs no version step.
_REMOVED_LEAVES = (
    'models/radiationModels/soot/mixtureFraction/sootCoeffs',             # FA-RA-6
    'models/radiationModels/absorptionEmission/binary/absorptivity',      # FA-RA-11
    'models/radiationModels/absorptionEmission/binary/emissivity',        # FA-RA-11
    'models/radiationModels/absorptionEmission/binary/E',                 # FA-RA-11
    'models/radiationModels/viewFactor/agglomeration/rawDict',            # FA-RA-4
    'materials/material/absorptionCoefficient',                           # FA-RC2-16
    'regions/region/cellZones/cellZone/mrf/staticBoundaries',             # FA-RB2-4
    'models/fvModels/rotorDisk/rhoInf',                                   # FA-RB2-5
)


def _dropRemovedLeaves(root: etree.Element) -> list:
    """Remove the leaves of _REMOVED_LEAVES a project still holds."""
    dropped = []
    for path in _REMOVED_LEAVES:
        xp = './' + '/'.join(f'{{{_ns}}}{part}' for part in path.split('/'))
        for leaf in root.findall(xp):
            leaf.getparent().remove(leaf)
            dropped.append(path)
    return dropped


def _backfillOptionalLeaves(root: etree.Element) -> list:
    """Fill minOccurs="0" leaves a project lacks from foamflow.cfg.xml.

    A leaf added to the schema as optional needs no version step, so a project
    saved before it existed opens without it, and a page that writes the leaf
    with setValue then fails with LookupError (A5-01: six solutionControls
    leaves of 2026-10-31 locked the Numerical Conditions page). This runs on
    every open, migrated or not.

    Only leaves whose default text means "say nothing" are added: empty text,
    or text equal to the XSD `default`. Such a leaf writes the same output as
    no leaf. The walk follows the default document through elements that are
    unique there and carry no attributes, so keyed entities (regions,
    materials, boundary conditions) are never touched. If the document is not
    valid afterwards, every added leaf is taken out again.
    """
    from foamflow.coredb.coredb import _insert_in_order

    added = []

    def walk(defaultParent, projectParents):
        tags = [c.tag for c in defaultParent if isinstance(c.tag, str)]
        parentTag = etree.QName(defaultParent).localname
        for defaultChild in defaultParent:
            if not isinstance(defaultChild.tag, str) or tags.count(defaultChild.tag) > 1:
                continue
            if defaultChild.attrib:
                continue
            if len(defaultChild):
                matches = [c for p in projectParents for c in p.findall(defaultChild.tag)
                           if not c.attrib]
                if matches:
                    walk(defaultChild, matches)
                continue
            text = (defaultChild.text or '').strip()
            if text and text != _xsdDefault(parentTag, etree.QName(defaultChild).localname):
                continue
            for parent in projectParents:
                if parent.find(defaultChild.tag) is not None:
                    continue
                leaf = etree.Element(defaultChild.tag)
                leaf.text = text or None
                _insert_in_order(parent, leaf)
                added.append(leaf)

    walk(_defaultConfig(), [root])
    if not added:
        return added
    if not _xsd().validate(root.getroottree()):
        logger.warning('Optional-leaf backfill left the document invalid; '
                       'the %d added leaf/leaves were taken out again', len(added))
        for leaf in added:
            leaf.getparent().remove(leaf)
        return []
    logger.info('Added %d optional leaf/leaves the project predates: %s', len(added),
                ', '.join(sorted({_localPath(e) for e in added})))
    return added


def _localPath(element) -> str:
    names = [etree.QName(e).localname for e in element.iterancestors()]
    return '/' + '/'.join(reversed(names[:-1])) + '/' + etree.QName(element).localname


def _repairBaffleWorkflowOrder(root: etree.Element) -> int:
    """T3-07. Put a region's <baffleWorkflow> back at its schema position.

    RegionDB.setBaffleWorkflow used to append the element at the end of the
    region, after an existing <numerics> or <solidTransport>; the save then
    reported success and the project failed validation on the next open.
    Only the element's position changes, never its content.
    """
    from foamflow.coredb.coredb import _insert_in_order

    moved = 0
    for region in root.iterfind('regions/region', namespaces=_nsmap):
        workflow = region.find('baffleWorkflow', namespaces=_nsmap)
        if workflow is None:
            continue
        names = [etree.QName(c).localname for c in region if isinstance(c.tag, str)]
        position = names.index('baffleWorkflow')
        if not any(n in ('numerics', 'solidTransport') for n in names[:position]):
            continue
        tail = workflow.tail
        region.remove(workflow)
        workflow.tail = tail
        _insert_in_order(region, workflow)
        moved += 1
    if moved:
        logger.info('Moved %d misplaced baffleWorkflow element(s) to their schema position', moved)
    return moved


# --------------------------------------------------------------------------- #
# Stored values of options that were removed because OpenFOAM 13 cannot run
# them. Dropping the leaf lets the reader fall back to its default.
# --------------------------------------------------------------------------- #
_REMOVED_OPTION_VALUES = (
    # FA-RC-5: diameterModels/sphericalDiameter/sphericalDiameter.C:31-37 is never
    # added to the run-time table; the writer default is `constant`.
    ('.//pair/diameterModel', 'spherical'),
)


def _dropRemovedOptionValues(root: etree.Element) -> int:
    dropped = 0
    for path, value in _REMOVED_OPTION_VALUES:
        for leaf in root.iterfind(path, namespaces=_nsmap):
            if (leaf.text or '').strip() == value:
                leaf.getparent().remove(leaf)
                dropped += 1
    if dropped:
        logger.info('Dropped %d stored value(s) of removed options', dropped)
    return dropped


def _clearAxisLimitAngle(root: etree.Element) -> int:
    """FA-RB-004: the axis rotation constraint has no angle limit in OpenFOAM 13
    (sixDoFRigidBodyMotionAxisConstraint.C:88-104 reads only axis); a stored
    limitAngle=true is cleared so nothing pretends to limit the rotation."""
    cleared = 0
    for leaf in root.iterfind('.//rigidBodyMotion/limitAngle', namespaces=_nsmap):
        if (leaf.text or '').strip() == 'true':
            leaf.text = 'false'
            cleared += 1
    return cleared


def _renameKIWallBoiling(root: etree.Element) -> int:
    """FA-RW1-1: OpenFOAM 13 knows the Kocamustafaogullari-Ishii nucleation-site, departure-diameter and
    departure-frequency models only as KocamustafaogullariIshii (TypeName in
    KocamustafaogullariIshiiNucleationSite.H:90, ...DepartureDiameter.H:93, ...DepartureFrequency.H:89);
    the long names a stored wall-boiling stack may carry are renamed."""
    pattern = re.compile(r'\bKocamustafaogullariIshii(?:NucleationSite|DepartureDiameter|DepartureFrequency)\b')
    renamed = 0
    for leaf in root.iterfind('.//fvModels/wallBoilingModels', namespaces=_nsmap):
        text, n = pattern.subn('KocamustafaogullariIshii', leaf.text or '')
        if n:
            leaf.text = text
            renamed += n
    return renamed
# FA-RG2-1. Energy words OpenFOAM 13 does not have.
# --------------------------------------------------------------------------- #
_NON_V13_ENERGY = {'enthalpy': 'sensibleEnthalpy', 'internalEnergy': 'sensibleInternalEnergy'}


def _repairNonV13EnergyForms(root: etree.Element) -> int:
    """A material's thermoType/energy `enthalpy` or `internalEnergy` (offered by the material
    dialog before FA-RG2-1) becomes the sensible form; OpenFOAM 13 has neither word
    (src/thermophysicalModels/specie/thermo)."""
    changed = 0
    for energy in root.iterfind('materials/material/thermoType/energy', namespaces=_nsmap):
        word = (energy.text or '').strip()
        if word in _NON_V13_ENERGY:
            energy.text = _NON_V13_ENERGY[word]
            changed += 1
    if changed:
        logger.info('Replaced %d non-OpenFOAM-13 energy form(s) with the sensible form', changed)
    return changed


_backfillOptionalLeaves_before_energy = _backfillOptionalLeaves


def _backfillOptionalLeaves(root: etree.Element) -> list:
    _repairNonV13EnergyForms(root)   # runs on every open, migrated or not
    return _backfillOptionalLeaves_before_energy(root)


# --------------------------------------------------------------------------- #
# FA-RG-4. Pressure interpolation words OpenFOAM 13 does not have.
# --------------------------------------------------------------------------- #
def _repairNonV13PressureInterpolation(root: etree.Element) -> int:
    """numericalConditions/discretizationSchemes/pressure `momentumWeighted` or
    `momentumWeightedReconstruct` becomes `linear`; neither is an OpenFOAM 13 scheme and
    the Numerical Conditions page no longer offers the choice."""
    changed = 0
    for leaf in root.iterfind('numericalConditions/discretizationSchemes/pressure', namespaces=_nsmap):
        if (leaf.text or '').strip() != 'linear':
            leaf.text = 'linear'
            changed += 1
    return changed


_backfillOptionalLeaves_before_pressure = _backfillOptionalLeaves


def _backfillOptionalLeaves(root: etree.Element) -> list:
    _repairNonV13PressureInterpolation(root)   # runs on every open, migrated or not
    return _backfillOptionalLeaves_before_pressure(root)


# --------------------------------------------------------------------------- #
# FA-RG-11. Density Limits (rhoMin / rhoMax) are not OpenFOAM 13 keys.
# --------------------------------------------------------------------------- #
def _dropDensityLimits(root: etree.Element) -> int:
    """Remove numericalConditions/solutionControls/densityMin and densityMax; v13 refuses
    rhoMin / rhoMax (pressureReference.C:95-104) and shockFluid reads neither."""
    dropped = 0
    for leaf in ('densityMin', 'densityMax'):
        for e in list(root.iterfind(f'numericalConditions/solutionControls/{leaf}', namespaces=_nsmap)):
            e.getparent().remove(e)
            dropped += 1
    return dropped


_backfillOptionalLeaves_before_density = _backfillOptionalLeaves


def _backfillOptionalLeaves(root: etree.Element) -> list:
    _dropDensityLimits(root)   # runs on every open, migrated or not
    return _backfillOptionalLeaves_before_density(root)


# --------------------------------------------------------------------------- #
# FA-RG-8. Maximum Diffusion Number (controlDict maxDi) is not an OpenFOAM 13 key.
# --------------------------------------------------------------------------- #
def _dropMaxDiffusionNumber(root: etree.Element) -> int:
    """Remove runCalculation/runConditions/maxDiffusionNumber; no v13 code reads maxDi
    (applications/modules/solid/solid.C:55-58 reads only maxDeltaT)."""
    dropped = 0
    for e in list(root.iterfind('runCalculation/runConditions/maxDiffusionNumber', namespaces=_nsmap)):
        e.getparent().remove(e)
        dropped += 1
    return dropped


_backfillOptionalLeaves_before_max_di = _backfillOptionalLeaves


def _backfillOptionalLeaves(root: etree.Element) -> list:
    _dropMaxDiffusionNumber(root)   # runs on every open, migrated or not
    return _backfillOptionalLeaves_before_max_di(root)


# FA-RG-8 (and FA-RG-4): leaves the schema no longer declares, or values it no longer
# enumerates, must be repaired BEFORE _backfillRequiredDefaults validates: an unexpected
# element or enum value is not a "Missing child" error, so the default backfill stops at
# it and every later required default is left out.
_V13_PRE_VALIDATION_REPAIRS = [_repairNonV13PressureInterpolation, _dropMaxDiffusionNumber]
_backfillRequiredDefaults_before_v13_repairs = _backfillRequiredDefaults


def _backfillRequiredDefaults(root: etree.Element, rounds: int = 40) -> int:
    for repair in _V13_PRE_VALIDATION_REPAIRS:
        repair(root)
    return _backfillRequiredDefaults_before_v13_repairs(root, rounds)

# --------------------------------------------------------------------------- #
# FA-RG-2. Spalart-Allmaras DES low-Re damping is not an OpenFOAM 13 switch.
# --------------------------------------------------------------------------- #
def _dropLowReDamping(root: etree.Element) -> int:
    """Remove models/turbulenceModels/des/spalartAllmarasOptions/lowReDamping; v13
    SpalartAllmarasDES reads only coefficients (SpalartAllmarasDES.C:243-254)."""
    dropped = 0
    for options in root.iterfind('models/turbulenceModels/des/spalartAllmarasOptions', namespaces=_nsmap):
        for e in list(options):
            if etree.QName(e).localname == 'lowReDamping':
                options.remove(e)
                dropped += 1
        if len(options) == 0:
            options.text = None   # the schema declares an empty element: no whitespace either
    return dropped


_V13_PRE_VALIDATION_REPAIRS.append(_dropLowReDamping)
_backfillOptionalLeaves_before_low_re = _backfillOptionalLeaves


def _backfillOptionalLeaves(root: etree.Element) -> list:
    _dropLowReDamping(root)   # runs on every open, migrated or not
    return _backfillOptionalLeaves_before_low_re(root)


#: Leaves the schema no longer declares (nothing reads or writes them). A project
#: saved before they were retired still holds them; they are dropped on open so
#: the old project validates. (path from the project root, local names)
_RETIRED_LEAVES = (
    'numericalConditions/advanced/equations/species',   # FA-A13-2
    'general/atmosphericBoundaryLayer/pasquillStability',          # FA-RF-008
    'regions/region/boundaryConditions/boundaryCondition/subsonicOutflow',  # FA-A11-5
    'regions/region/boundaryConditions/boundaryCondition/group',   # FA-A11-6
    'regions/region/boundaryConditions/boundaryCondition/members',  # FA-A11-6
    'runCalculation/parallel',   # OWNERQ5 B 2026-12-04: Parallel Environment dialog owns np/hostfile
)


def _dropRetiredLeaves(root: etree.Element) -> int:
    """Remove the retired leaves of _RETIRED_LEAVES from a stored project."""
    dropped = 0
    for path in _RETIRED_LEAVES:
        for element in root.findall(path, namespaces=_nsmap):
            element.getparent().remove(element)
            dropped += 1
    if dropped:
        logger.info('Dropped %d retired leaf/leaves the schema no longer declares', dropped)
    return dropped


# Correction wave PK-MOD-B. Leaves withdrawn from the schema because OpenFOAM
# 13 has no reader for them. A stored project may still hold them; they are
# dropped on every open, before the schema check, so the project opens.
# Each entry: (path relative to the root, with the default namespace, reason).
# --------------------------------------------------------------------------- #
_WITHDRAWN_LEAVES = [
    # FA-RE-008: the film BC neighbour comes from the mapped patch in
    # polyMesh/boundary (mappedFilmPressureFvPatchScalarField.C:76-78).
    'regions/region/boundaryConditions/boundaryCondition/film/neighborRegion',
    'regions/region/boundaryConditions/boundaryCondition/film/neighborPatch',
    # FA-RE-012: scalarTransport reads no tolerance (scalarTransport.C:174-199).
    'models/userDefinedScalars/scalar/transport/tolerance',
    # FA-A02-9: XiFluid picks its solved fields itself (XiFluid.C:103-115).
    'models/premixedXi/fields',
]


def _dropWithdrawnLeaves(root: etree.Element) -> int:
    dropped = 0
    for path in _WITHDRAWN_LEAVES:
        for leaf in root.iterfind(path, namespaces=_nsmap):
            leaf.getparent().remove(leaf)
            dropped += 1
    if dropped:
        logger.info('Dropped %d withdrawn leaf/leaves (no OpenFOAM 13 reader)', dropped)
    return dropped


# --------------------------------------------------------------------------- #
# Owner 2026-11-18: the drag swarm correction is stored under its v13 TypeName.
# noSwarm.H:60 declares TypeName("none"); the class name `noSwarm` a project
# stored before is read as `none` on every open (the written case is unchanged:
# momentum_transfer.py wrote `type none;` for both).
# --------------------------------------------------------------------------- #
def _renameNoSwarm(root: etree.Element) -> int:
    renamed = 0
    for leaf in root.iterfind('regions/region/phaseInteractions/interactionModels/eulerEuler/pairs/pair/'
                              'dragSwarmCorrection', namespaces=_nsmap):
        if (leaf.text or '').strip() == 'noSwarm':
            leaf.text = 'none'
            renamed += 1
    if renamed:
        logger.info('Swarm correction noSwarm stored as the v13 name none (%d pair(s))', renamed)
    return renamed


_backfillOptionalLeaves_before_swarm = _backfillOptionalLeaves


def _backfillOptionalLeaves(root: etree.Element) -> list:
    _renameNoSwarm(root)   # runs on every open, migrated or not
    return _backfillOptionalLeaves_before_swarm(root)


# --------------------------------------------------------------------------- #
# FF-0406 (owner decision 2026-11-20). The Advanced dialog's three energy-term
# boxes are removed: no OpenFOAM 13 code reads includeViscousDissipation,
# includeKineticEnergy or includePressureWork (git grep over the whole
# OpenFOAM-13 tree, tag 20260212: no hit). A stored project may still hold the
# three leaves under numericalConditions/advanced/equations/energy; they are
# dropped on every open, before the schema check, so the project opens. The
# energy element keeps its `disabled` attribute and is left empty (no text).
# --------------------------------------------------------------------------- #
_FF0406_ENERGY_TERM_LEAVES = ('includeViscousDissipationTerms', 'includeKineticEnergyTerms',
                              'includePressureWorkTerms')


def _dropEnergyTermLeaves(root: etree.Element) -> int:
    dropped = 0
    for energy in root.iterfind('numericalConditions/advanced/equations/energy', namespaces=_nsmap):
        for leaf in list(energy):
            if isinstance(leaf.tag, str) and etree.QName(leaf).localname in _FF0406_ENERGY_TERM_LEAVES:
                energy.remove(leaf)
                dropped += 1
        if len(energy) == 0:
            energy.text = None   # the schema declares an empty element: no whitespace either
    if dropped:
        logger.info('Dropped %d energy-term leaf/leaves (FF-0406: no OpenFOAM 13 reader)', dropped)
    return dropped


_dropWithdrawnLeaves_before_energy_terms = _dropWithdrawnLeaves


def _dropWithdrawnLeaves(root: etree.Element) -> int:   # noqa: F811
    return _dropEnergyTermLeaves(root) + _dropWithdrawnLeaves_before_energy_terms(root)


# R11.14 A2 a23x (FF-1116t): `_xsdDefault` scanned the whole schema on every call, and
# `_backfillOptionalLeaves` calls it for every text leaf of the default configuration
# (~540 calls, 0.7 s on the GUI thread at every project open).  The same answers come
# from one index of the schema, built on the first call: per parent name, the first
# default of each child name in the scan's order (parents in document order, then their
# descendants, the parent itself included), and the document-wide first default as the
# fallback.  Appended so no register-cited line moves.
_xsdScanDefault = _xsdDefault
_xsdDefaultIndex = None


def _buildXsdDefaultIndex():
    global _xsdTree
    if _xsdTree is None:
        _xsdTree = etree.parse(resource.file('configurations/foamflow.cfg.xsd'))
    xs = '{http://www.w3.org/2001/XMLSchema}element'
    perParent: dict = {}
    anywhere: dict = {}
    for parent in _xsdTree.iter(xs):
        table = perParent.setdefault(parent.get('name'), {})
        for child in parent.iter(xs):
            default = child.get('default')
            if default is not None:
                table.setdefault(child.get('name'), default)
    for child in _xsdTree.iter(xs):
        default = child.get('default')
        if default is not None:
            anywhere.setdefault(child.get('name'), default)
    return perParent, anywhere


def _xsdDefault(parentTag: str, childTag: str):
    """The `default` the XSD declares for <parentTag><childTag>, or None (indexed)."""
    global _xsdDefaultIndex
    if _xsdDefaultIndex is None:
        _xsdDefaultIndex = _buildXsdDefaultIndex()
    perParent, anywhere = _xsdDefaultIndex
    found = perParent.get(parentTag, {}).get(childTag)
    return found if found is not None else anywhere.get(childTag)
