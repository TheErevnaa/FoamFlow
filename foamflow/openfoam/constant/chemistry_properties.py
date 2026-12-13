# -*- coding: utf-8 -*-
from foamflow_core.openfoam.dictionary.dictionary_file import DictionaryFile; from foamflow.openfoam.generation_report import writer_fault
from foamflow.coredb.species_combustion_model_db import SpeciesCombustionModelDB; from foamflow.coredb.isat_controls import ISAT_KEYS, ISAT_REQUIRED, ISAT_SCALES  # noqa: E702
from foamflow.openfoam.v13.combustion_registry import CHEMISTRY_WORKFLOWS
from foamflow.openfoam.file_system import FileSystem


class ChemistryProperties(DictionaryFile):
    """Generates constant/chemistryProperties for reacting flows in v13."""

    def __init__(self, region: str):
        super().__init__(FileSystem.caseRoot(), self.constantLocation(region), 'chemistryProperties')
        self._region = region
        self._include_reactions = False

    def build(self):
        if self._data is not None:
            return self

        workflow = SpeciesCombustionModelDB.getWorkflowType()
        if workflow not in CHEMISTRY_WORKFLOWS:
            # FF-0037. This used to read `!= 'reactingMulticomponent'`, which
            # sent `zoneCombustion` -- a workflow whose child model integrates
            # finite-rate chemistry -- down the two-keyword branch below. v13
            # reads `chemistryType` before it reads `chemistry`, so that file
            # stops the run in `basicChemistryModel::New` with "Template
            # parameter based chemistry solver selection is no longer
            # supported".
            #
            # The tuple is shared with the adapter that decides whether to
            # WRITE this file at all, so the two gates are now decided from one
            # fact rather than from two leaves that never consulted each other.
            # Outside those workflows the adapter asks for no chemistryProperties
            # (FF-0037 correction (a)) and this branch is reached only by the
            # dialog's preview, where a short dictionary is harmless.
            self._data = {
                'chemistry': 'false',
                'reactions': {}
            }
            return self

        params = SpeciesCombustionModelDB.getChemistryParams()
        ext_files = SpeciesCombustionModelDB.getExternalDataFiles()

        self._data = {
            'chemistry': 'true' if params.get('enabled', False) else 'false',
            'chemistryType': {
                'solver': params.get('solver', 'ode'),
                'method': params.get('method', 'chemistryModel')
            },
            'initialChemicalTimeStep': params.get('initialChemicalTimeStep', 1e-7),
            'maxChemicalTimeStep': params.get('maxChemicalTimeStep'),  # None: GG-134; DF-06 no 1e-4 fallback
            'log': 'true' if params.get('log', False) else 'false',
            'cpuLoad': 'true' if params.get('cpuLoad', False) else 'false',
            'jacobian': params.get('jacobian', 'fast'),
            # AUDIT (generated-default, intentional): the ODE integrator
            # coefficients are emitted with sound OpenFOAM defaults rather than
            # user-authored — finite-rate cases (165/19) run with these. Reads
            # from getChemistryParams first so they become user-editable simply by
            # user-authored: species_combustion_dialog.py reads and writes
            # odeSolver/odeRelTol/odeAbsTol and species_combustion_model_db.py
            # persists them, so a blank field falls back to these and a filled
            # one wins. (The previous text called this deferred and needing an
            # XSD element; that was stale. FF-0083 records it so the gap is not
            # re-derived.)
            'odeCoeffs': {
                'solver': params.get('odeSolver', 'Rosenbrock34'),
            }
        }

        # DF-07 (2026-12-07): blank absTol / relTol = not written; v13 applies small (machine epsilon,
        # ~2.22e-16) and 1e-4 (ODESolver.C:65-66; doubleScalar.H:60-61).
        for _key, _leafname in (('absTol', 'odeAbsTol'), ('relTol', 'odeRelTol')):
            if params.get(_leafname) not in (None, ''):
                self._data['odeCoeffs'][_key] = params[_leafname]

        # GG-134: unlimited = not written (v13 great, basicChemistryModel.C:69).
        if self._data['maxChemicalTimeStep'] is None:
            del self._data['maxChemicalTimeStep']
        _add_tdac(self._data, params.get('tdac'))

        # Determine reaction include filename
        try:
            mech_params = SpeciesCombustionModelDB.getReactionMechanismParams()
        except Exception as exc:
            writer_fault('chemistry_properties.build', exc); mech_params = {}
        from foamflow.openfoam.constant.raw_data_file import reactions_file_name  # LWB-029
        self._reactions_target = reactions_file_name(mech_params, ext_files); _add_solver_coeffs(self._data, params)  # WB-054

        if 'reactions' in ext_files or mech_params.get('mode', 'none') != 'none':
            self._include_reactions = True
        else:
            self._data['reactions'] = {}

        return self

    def write(self):
        super().write()
        if self._include_reactions and self._data:
            path = self.fullPath()
            target = getattr(self, '_reactions_target', 'reactions')
            with open(path, 'a') as f:
                f.write(f'\n#include "{target}"\n')


def _fuel_species(text):
    """`CH4 1 C2H6 0.5` or `((CH4 1)(C2H6 0.5))` -> `((CH4 1)(C2H6 0.5))`
    (DAC.C:187, List<Tuple2<word, scalar>>)."""
    toks = text.replace('(', ' ').replace(')', ' ').split()
    return '(' + ''.join(f'({toks[i]} {toks[i + 1]})'
                         for i in range(0, len(toks) - 1, 2)) + ')'


def tdacRefusal(tdac, missing_elements=()) -> str:
    """AUD-036: why a TDAC block v13 would reject at start cannot be saved ('' = fine).

    DAC.C:177-197: with automaticSIS on, `fuelSpecies` is looked up with no default as
    List<Tuple2<word, scalar>> (name + number pairs). The writer omits an empty fuelSpecies,
    so the case would stop at start-up."""
    if not tdac or (tdac.get('reductionMethod') or 'DAC') != 'DAC':
        return ''
    if missing_elements:  # FA-RL6-1: DAC.C:120-123, multicomponentMixture.C:104-110
        return ('DAC reduction needs the Elements of every specie (Materials); '
                'missing for: %s.' % ', '.join(missing_elements))
    if (tdac.get('automaticSIS') or 'off') not in ('on', 'true', 'yes'):
        return ''
    toks = str(tdac.get('fuelSpecies') or '').replace('(', ' ').replace(')', ' ').split()
    if not toks:
        return 'DAC with Automatic SIS on needs the Fuel Species (name and mass fraction pairs, e.g. CH4 1).'
    try:
        ok = len(toks) % 2 == 0 and all(float(toks[i]) is not None for i in range(1, len(toks), 2))
    except ValueError:
        ok = False
    if not ok:
        return 'DAC Fuel Species must be pairs of a species name and a number, e.g. CH4 1 C2H6 0.5.'
    return ''


def _reduction_block(tdac):
    """MOD-029. Reduction `method` DAC | DRG | DRGEP | EFA | PFA; each writes only
    the keys its v13 constructor reads (chemistryReductionMethod.C:64-68 reads
    `log`/`tolerance`; DRG.C:40 / PFA.C:40 `initialSet`; DRGEP.C:48-57 `initialSet`
    + `NGroupBased`; EFA.C:77 `sortPart` and no initialSet; DAC.C:90-117 `initialSet`,
    `automaticSIS`, `forceFuelInclusion`, `phiTol`, `NOxThreshold`, and
    `fuelSpecies` when automaticSIS is on, DAC.C:186). Default DAC output is
    unchanged."""
    method = tdac.get('reductionMethod') or 'DAC'
    red = {'method': method,
           'tolerance': tdac.get('reductionTolerance') or '1e-4'}
    if method != 'EFA':
        red['initialSet'] = (tdac.get('initialSet') or '').split()
    if method == 'DAC':
        sis = tdac.get('automaticSIS') or 'off'
        red['automaticSIS'] = sis
        if sis in ('on', 'true', 'yes') and tdac.get('fuelSpecies'):
            red['fuelSpecies'] = _fuel_species(tdac['fuelSpecies'])
        for k in ('forceFuelInclusion', 'phiTol', 'NOxThreshold'):
            if tdac.get(k):
                red[k] = tdac[k]
    elif method == 'DRGEP' and tdac.get('NGroupBased'):
        red['NGroupBased'] = tdac['NGroupBased']
    elif method == 'EFA' and tdac.get('sortPart'):
        red['sortPart'] = tdac['sortPart']
    return red


def _add_tdac(data, tdac):
    """GG-172/341 (t155 DLR_A_LTS, t158/t160 *_GRI_TDAC).

    v13 builds reduction/tabulation only when the sub-dict is present
    (chemistryReductionMethodNew.C:40, chemistryTabulationMethodNew.C:39) and
    reads `method` with lookup. The tutorials' TDAC cfg sets DAC and ISAT but
    its initialSet/fuelSpecies are methane-specific, so the blocks are written
    explicitly: DAC needs initialSet (DAC.C:90); automaticSIS off avoids the
    fuelSpecies and CO2/CO/HO2/H2O requirement (DAC.C:173-188). ISAT reads the
    four scaleFactor entries with lookup (ISAT.C:119-134) and binaryTree reads
    maxNLeafs with lookup (binaryTree.C:145); the tree controls are the cfg's
    (etc/caseDicts/solvers/chemistry/TDAC/chemistryProperties.cfg), checked by
    a v13 foamRun of counterFlowFlame2D_GRI_TDAC with this block.
    """
    if not tdac:
        return
    _refuse_dac(tdac)  # RX2-007
    data['reduction'] = _reduction_block(tdac)
    data['tabulation'] = {
        'method': 'ISAT',
        'tolerance': tdac.get('tabulationTolerance') or '3e-3',
        # GW.7 PF-35: the keys v13 looks up with no default start at the cfg's
        # values; another key is written only when set, else v13 applies its
        # own default (ISAT.C:59-94, binaryTree.C:148-150).
        **{key: tdac[leaf] for leaf, key, _kind in ISAT_KEYS
           if tdac.get(leaf) not in (None, '') and leaf != 'maxNLeafs'},
        'maxNLeafs': tdac.get('maxNLeafs') or ISAT_REQUIRED['maxNLeafs'],
        'scaleFactor': {
            **{key: tdac.get(leaf) or ISAT_REQUIRED[leaf]
               for leaf, key in ISAT_SCALES},
            # a specie named here leaves otherSpecies (ISAT.C:120-130)
            **dict(_pairs(tdac.get('scaleFactorSpecies'))),
        },
    }


def _add_solver_coeffs(data, params):
    """WB-054 (t033 counterFlowFlame2D, t157 counterFlowFlame2DLTS).

    v13 EulerImplicit.C:41 reads subDict("EulerImplicitCoeffs").lookup("cTauChem")
    with no default, so `solver EulerImplicit` without the block aborts
    ("keyword EulerImplicitCoeffs is undefined"). The tutorials use cTauChem 1,
    which is also what the per-phase writer (phase_combustion_properties.py)
    writes. A stored `cTauChem` chemistry parameter wins when present.
    """
    if (data.get('chemistryType') or {}).get('solver') != 'EulerImplicit':
        return
    data['EulerImplicitCoeffs'] = {'cTauChem': params.get('cTauChem') or CTAUCHEM_START}


def _refuse_dac(tdac):
    """RX2-007, the Generate half of the save refusal: DAC needs the elements of
    every specie (DAC.C:120-123; multicomponentMixture.C:111 stops with
    "Elemental composition not specified"), judged on the mixtures the regions
    hold now -- the save judged the mixture it was assigning."""
    from foamflow.coredb import coredb
    from foamflow.openfoam.constant.specie_extras import speciesWithoutElements
    text = tdacRefusal(tdac, missing_elements=speciesWithoutElements(coredb.CoreDB()))
    if text:
        raise ValueError(text + ' (Models > Species & Combustion > Chemistry, or the specie Elements on Materials)')


# ---- GW.7 PF-35 / PF-36 (2026-12-11): the ISAT controls and cTauChem --------------------------------------------
CTAUCHEM_START = '1'   # v13 has no default (EulerImplicit.C:39-42); five of the six v13 tutorials state 1


def _pairs(text) -> list:
    """`CH4 1 O2 0.5` or `(CH4 1)(O2 0.5)` -> [('CH4', '1'), ('O2', '0.5')]."""
    toks = str(text or '').replace('(', ' ').replace(')', ' ').split()
    return list(zip(toks[::2], toks[1::2]))


def _finite(text):
    import math
    try:
        value = float(str(text))
    except ValueError:
        return None
    return value if math.isfinite(value) else None


def isatRefusal(tdac) -> str:
    """Why v13 could not read or use a stored ISAT value ('' = fine). A blank optional value is fine: it is not
    written. The scale factors divide (chemPointISAT.C:291, 382), so zero stops the run."""
    if not tdac:
        return ''
    for leaf, key, kind in ISAT_KEYS:
        text = str(tdac.get(leaf) if tdac.get(leaf) is not None else '').strip()
        if not text:
            continue
        if kind == 'switch':
            if text not in ('true', 'false'):
                return f'ISAT {key} must be true or false.'
        elif kind == 'label':
            if not text.isdigit() or (leaf == 'maxNLeafs' and int(text) < 1):
                return f'ISAT {key} must be a whole number, {1 if leaf == "maxNLeafs" else 0} or more.'
        elif _finite(text) is None:
            return f'ISAT {key} must be a number.'
    for leaf, key in ISAT_SCALES:
        text = str(tdac.get(leaf) if tdac.get(leaf) is not None else '').strip()
        if text and not (_finite(text) or 0) > 0:
            return f'ISAT scale factor {key} must be a number greater than 0.'
    raw = str(tdac.get('scaleFactorSpecies') or '')
    toks = raw.replace('(', ' ').replace(')', ' ').split()
    if len(toks) % 2 or any(not (_finite(v) or 0) > 0 for v in toks[1::2]):
        return ('ISAT species scale factors must be pairs of a species name and a number greater than 0, '
                'e.g. CH4 1 O2 0.5.')
    names = toks[::2]
    wrong = [n for n in names if n in [key for _leaf, key in ISAT_SCALES] or names.count(n) > 1]
    if wrong:
        return f'ISAT species scale factors: {wrong[0]} has its own field or is given twice.'
    return ''


_tdacRefusal_before_isat = tdacRefusal


def tdacRefusal(tdac, missing_elements=()) -> str:  # noqa: F811
    return _tdacRefusal_before_isat(tdac, missing_elements) or isatRefusal(tdac)


tdacRefusal.__wrapped__ = _tdacRefusal_before_isat


def cTauChemRefusal(params) -> str:
    """Why this cTauChem cannot be saved ('' = fine, or not given): the time step is cTauChem times the smallest
    chemical time (EulerImplicit.C:103)."""
    if not params or params.get('cTauChem') is None or (
            params.get('solver', 'EulerImplicit') != 'EulerImplicit' and not str(params['cTauChem']).strip()):
        return ''
    if not (_finite(params['cTauChem']) or 0) > 0:
        return 'cTauChem of the EulerImplicit chemistry solver must be a number greater than 0.'
    return ''


def storedCTauChem() -> str:
    """The cTauChem of Species & Combustion, for a per-phase entry that states none."""
    try:
        return str(SpeciesCombustionModelDB.getChemistryParams().get('cTauChem') or CTAUCHEM_START)
    except (LookupError, ValueError, TypeError):
        return CTAUCHEM_START
