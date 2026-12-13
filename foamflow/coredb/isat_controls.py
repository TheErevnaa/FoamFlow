# -*- coding: utf-8 -*-
"""The ISAT tabulation controls OpenFOAM 13 reads (GW.7 PF-35).

chemistryModel/tabulation/ISAT: ISAT.C:59-94 and binaryTree.C:145-150 read the controls, ISAT.C:117-134 the
scale factors. Each is one optional leaf of /models/chemistry/tdac; a leaf that is absent is not written.
"""

#: (leaf of /models/chemistry/tdac, OpenFOAM key, kind)
ISAT_KEYS = (
    ('tabulationLog', 'log', 'switch'), ('printProportion', 'printProportion', 'switch'),
    ('maxNLeafs', 'maxNLeafs', 'label'), ('max2ndSearch', 'max2ndSearch', 'label'),
    ('maxDepthFactor', 'maxDepthFactor', 'scalar'), ('minBalanceThreshold', 'minBalanceThreshold', 'scalar'),
    ('checkEntireTreeInterval', 'checkEntireTreeInterval', 'label'), ('chPMaxLifeTime', 'chPMaxLifeTime', 'label'),
    ('growPoints', 'growPoints', 'switch'), ('maxGrowth', 'maxGrowth', 'label'),
    ('maxNumNewDim', 'maxNumNewDim', 'label'), ('MRURetrieve', 'MRURetrieve', 'switch'),
    ('maxMRUSize', 'maxMRUSize', 'label'))
#: (leaf, entry of the scaleFactor dictionary)
ISAT_SCALES = (('scaleFactorOtherSpecies', 'otherSpecies'), ('scaleFactorTemperature', 'Temperature'),
               ('scaleFactorPressure', 'Pressure'), ('scaleFactorDeltaT', 'deltaT'))
#: the keys OpenFOAM looks up with no default, at the values of its own etc/caseDicts/solvers/chemistry/TDAC
ISAT_REQUIRED = {'maxNLeafs': '2000', 'scaleFactorOtherSpecies': '1', 'scaleFactorTemperature': '10000',
                 'scaleFactorPressure': '1e15', 'scaleFactorDeltaT': '1'}
#: every leaf, in the order of the schema
ISAT_LEAVES = (tuple(leaf for leaf, _key, _kind in ISAT_KEYS) + tuple(leaf for leaf, _key in ISAT_SCALES)
               + ('scaleFactorSpecies',))
