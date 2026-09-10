# -*- coding: utf-8 -*-
from foamflow_core.openfoam.dictionary.dictionary_file import DictionaryFile
from foamflow.coredb.species_combustion_model_db import SpeciesCombustionModelDB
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
            'maxChemicalTimeStep': params.get('maxChemicalTimeStep', 1e-4),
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
                'absTol': params.get('odeAbsTol', 1e-12),
                'relTol': params.get('odeRelTol', 1e-7)
            }
        }

        # Determine reaction include filename
        try:
            mech_params = SpeciesCombustionModelDB.getReactionMechanismParams()
            self._reactions_target = mech_params.get('targetFile', 'reactions')
        except Exception:
            self._reactions_target = 'reactions'
            mech_params = {}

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
