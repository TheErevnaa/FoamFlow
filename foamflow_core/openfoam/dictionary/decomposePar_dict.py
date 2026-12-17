#!/usr/bin/env python
# -*- coding: utf-8 -*-

from enum import Enum

from foamflow_core.openfoam.dictionary.dictionary_file import DictionaryFile


class MethodType(Enum):
    NONE         = 'none'
    MANUAL       = 'manual'
    SIMPLE       = 'simple'
    HIERARCHICAL = 'hierarchical'
    # no kahip member: OpenFOAM 13 has no kahip decomposer (src/parallel/decompose holds decompositionMethods, metis, parMetis, ptscotch, scotch, zoltan)
    # FF-H1357: no metis member.  The stock openfoam13 package sets METIS_TYPE=none (etc/bashrc:107), so it ships
    # only lib/dummy/libmetisDecomp.so (src/dummyThirdParty/metis/dummyMetis.C: every decompose call is a FatalError).
    RANDOM       = 'random'
    SCOTCH       = 'scotch'
    STRUCTURED   = 'structured'
    MULTILEVEL   = 'multiLevel'


# Methods the V1 GUI offers.  scotch needs no coefficients; simple and
# hierarchical read <method>Coeffs.n (geometric.C:37, a Vector<label> whose
# product must equal numberOfSubdomains, geometric.C:41) and hierarchical also
# reads the mandatory 3-character order (hierarchical.C:63-65).  v13 selects
# the method through lookupBackwardsCompatible({"decomposer", "method"})
# (decompositionMethod.C:144) and the coefficients through
# subOrEmptyDict(method + "Coeffs") (decompositionMethod.C:179).
SUPPORTED_METHODS = (MethodType.SCOTCH, MethodType.SIMPLE, MethodType.HIERARCHICAL,
                     MethodType.NONE, MethodType.RANDOM,  # GAP-V01-84, GAP-V01-85: none.C, random.C:61-63 (seed optional)
                     MethodType.MULTILEVEL, MethodType.STRUCTURED)  # GAP-V01-83: multiLevel.C:248-281; GAP-V01-86: structured.C:57-66
# Methods a multiLevel level or the structured nested method may use: the plain methods above
# (each read by NewDecomposer from the level / structuredCoeffs dictionary, decompositionMethod.C:143-178).
NESTED_METHODS = ('scotch', 'simple', 'hierarchical', 'random', 'none')
# GAP-V01-91..94: decomposition constraints, type names as TypeName() in decompositionConstraints/*/*Constraint.H
# (preserveBaffles and refinementHistory read no keyword, preservePatches reads patches, preserveFaceZones reads zones).
CONSTRAINT_TYPES = ('preserveBaffles', 'refinementHistory', 'preservePatches', 'preserveFaceZones')
GEOMETRIC_METHODS = (MethodType.SIMPLE, MethodType.HIERARCHICAL)
DEFAULT_ORDER = 'xyz'
DISTRIBUTOR_ZOLTAN = 'zoltan'  # FF-1117k


def parseDivisions(value) -> tuple[int, int, int] | None:
    """Return (nx, ny, nz) from '1 5 1', '(1 5 1)' or a 3-sequence; None if invalid."""
    if value is None:
        return None
    if isinstance(value, str):
        parts = value.replace('(', ' ').replace(')', ' ').replace(',', ' ').split()
    else:
        parts = list(value)
    if len(parts) != 3:
        return None
    try:
        divisions = tuple(int(str(p)) for p in parts)
    except ValueError:
        return None
    if any(d < 1 for d in divisions):
        return None
    return divisions


def isValidOrder(order: str) -> bool:
    return isinstance(order, str) and len(order) == 3 and sorted(order) == ['x', 'y', 'z']


class DecomposeParDict(DictionaryFile):
    def __init__(self, casePath, rname: str = '', numCores: int = 1,
                 singleProcessorFaceSets: list[str] = None,
                 method: MethodType = MethodType.SCOTCH,
                 divisions=None, order: str = DEFAULT_ORDER, seed=None, constraints: dict = None,
                 levels: list = None, structured: dict = None, distributor: str = None):
        super().__init__(casePath, self.systemLocation(rname), 'decomposeParDict')

        self._numCores = int(numCores)
        if self._numCores < 1:
            raise ValueError('numberOfSubdomains must be at least 1.')
        self._rname = rname
        self._method = method if isinstance(method, MethodType) else MethodType(method)

        # Other enum members remain for dictionary-reading compatibility.
        if self._method not in SUPPORTED_METHODS:
            raise ValueError('FoamFlow V1 supports the scotch, simple, hierarchical, random, none, '
                             'multiLevel and structured decomposition methods.')

        self._divisions = None
        self._order = order or DEFAULT_ORDER
        if self._method in GEOMETRIC_METHODS:
            self._divisions = parseDivisions(divisions)
            if self._divisions is None:
                raise ValueError(f'{self._method.value} decomposition needs three positive divisions (n).')
            nx, ny, nz = self._divisions
            if nx * ny * nz != self._numCores:
                raise ValueError(
                    f'{self._method.value} decomposition divisions ({nx} {ny} {nz}) multiply to '
                    f'{nx * ny * nz}, not the {self._numCores} MPI processes.')
            if self._method is MethodType.HIERARCHICAL and not isValidOrder(self._order):
                raise ValueError(f'Hierarchical decomposition order "{self._order}" must be a permutation of xyz.')

        # GAP-V01-83: multiLevel levels; the product of their sub-domains must be numberOfSubdomains
        # (multiLevel.C:264-280).  GAP-V01-86: structured patches + nested method (structured.C:57-66).
        self._levels = None
        self._structured = None
        if self._method is MethodType.MULTILEVEL:
            if not levels:
                raise ValueError('multiLevel decomposition needs at least one level.')
            self._levels = [self._nestedMethod(level, None, f'level {i}') for i, level in enumerate(levels)]
            product = 1
            for level in self._levels:
                product *= level['numberOfSubdomains']
            if product != self._numCores:
                raise ValueError(f'multiLevel sub-domains multiply to {product}, '
                                 f'not the {self._numCores} MPI processes.')
        elif self._method is MethodType.STRUCTURED:
            structured = dict(structured or {})
            patches = [str(p) for p in structured.get('patches') or () if str(p).strip()]
            if not patches:
                raise ValueError('structured decomposition needs at least one patch.')
            nested = self._nestedMethod(structured, self._numCores, 'structured')
            del nested['numberOfSubdomains']  # set by structured.C:64 from the top level
            self._structured = {'patches': patches, **nested}

        # FF-1117k: the run-time distributor of a loadBalancer case (decompositionMethod.C:190-221 reads
        # "distributor", else "method"). Only zoltan is offered: stock v13 builds lib/openmpi-system/libzoltanDecomp.so
        # (Zoltan-3.90 linked in); metis/parMetis are dummy builds (lib/dummy, FF-H1357).
        if distributor not in (None, '', DISTRIBUTOR_ZOLTAN):
            raise ValueError(f'Distributor "{distributor}" is not offered (only {DISTRIBUTOR_ZOLTAN}).')
        self._distributor = distributor or None
        self._singleProcessorFaceSets = singleProcessorFaceSets if singleProcessorFaceSets is not None else []
        self._seed = None if seed in (None, '') else int(seed)  # random.C:61-63 reads seed with a clock default
        self._constraints = dict(constraints or {})
        for name, value in self._constraints.items():
            if name not in CONSTRAINT_TYPES:
                raise ValueError(f'Unknown decomposition constraint {name}.')
            if name in ('preservePatches', 'preserveFaceZones') and value and not list(value):
                raise ValueError(f'{name} needs at least one name.')

    @staticmethod
    def _nestedMethod(spec: dict, numberOfSubdomains, where: str) -> dict:
        """numberOfSubdomains + method + <method>Coeffs of one level / the structured method."""
        method = str(spec.get('method') or '')
        if method not in NESTED_METHODS:
            raise ValueError(f'{where}: method "{method}" is not offered.')
        if numberOfSubdomains is None:
            try:
                numberOfSubdomains = int(str(spec.get('n')))
            except ValueError:
                raise ValueError(f'{where}: the number of sub-domains must be a whole number.') from None
            if numberOfSubdomains < 1:
                raise ValueError(f'{where}: the number of sub-domains must be at least 1.')
        entry = {'numberOfSubdomains': numberOfSubdomains, 'method': method}
        if method in ('simple', 'hierarchical'):
            divisions = parseDivisions(spec.get('divisions'))
            if divisions is None or divisions[0] * divisions[1] * divisions[2] != numberOfSubdomains:
                raise ValueError(f'{where}: {method} needs three divisions that multiply to {numberOfSubdomains}.')
            coeffs = {'n': list(divisions)}
            if method == 'hierarchical':
                order = spec.get('order') or DEFAULT_ORDER
                if not isValidOrder(order):
                    raise ValueError(f'{where}: order "{order}" must be a permutation of xyz.')
                coeffs['order'] = order
            entry[f'{method}Coeffs'] = coeffs
        return entry

    def build(self):
        if self._data is not None:
            return self

        self._data = {
            'numberOfSubdomains': self._numCores,
            'method': self._method.value
        }

        if self._method is MethodType.SIMPLE:
            self._data['simpleCoeffs'] = {'n': list(self._divisions)}
        elif self._method is MethodType.HIERARCHICAL:
            self._data['hierarchicalCoeffs'] = {'n': list(self._divisions), 'order': self._order}

        if self._distributor == DISTRIBUTOR_ZOLTAN:
            # as tutorials incompressibleDenseParticleFluid/cyclone and multicomponentFluid/aachenBomb
            # system/decomposeParDict: loadBalancer multiConstraint gives nWeights > 1
            # (loadBalancer_fvMeshDistributor.C:188-196), which scotch refuses (decompositionMethod.C:85-91,
            # scotch.C:540) and zoltan accepts only with lb_method rcb (zoltan.C:331-337).
            self._data['distributor'] = DISTRIBUTOR_ZOLTAN
            self._data['libs'] = ['"libzoltanDecomp.so"']
            self._data['zoltanCoeffs'] = {'lb_method': 'rcb'}

        if self._levels is not None:
            self._data['multiLevelCoeffs'] = {f'level{i}': dict(level) for i, level in enumerate(self._levels)}
        if self._structured is not None:
            self._data['structuredCoeffs'] = dict(self._structured)

        if self._method is MethodType.RANDOM and self._seed is not None:
            self._data['randomCoeffs'] = {'seed': self._seed}

        if self._singleProcessorFaceSets:
            self._data.update({
                'constraints': {
                    'processors': {
                        'type': 'singleProcessorFaceSets',
                        # FA-A73-1: singleProcessorFaceSetsConstraint.C:59
                        'singleProcessorFaceSets': [[s, '-1'] for s in self._singleProcessorFaceSets],
                        'enabled': 'true',
                    }
                }
            })

        for name, value in self._constraints.items():
            if not value:
                continue
            entry = {'type': name}
            if name == 'preservePatches':
                entry['patches'] = list(value)
            elif name == 'preserveFaceZones':
                entry['zones'] = list(value)
            self._data.setdefault('constraints', {})[name] = entry

        return self
