# -*- coding: utf-8 -*-
"""Structured per-phase combustion + chemistry writers for multiphaseEuler reacting
phases (bubbleColumnEvaporatingReacting, titaniaSynthesis). Emit
constant/combustionProperties.<phase> and constant/chemistryProperties.<phase> from
structured eulerEuler/phaseCombustion + eulerEuler/phaseChemistry elements, retiring
the rawPhaseCombustionProperties / rawPhaseChemistryProperties YAML hooks."""
from foamflow_core.openfoam.dictionary.dictionary_file import DictionaryFile
from foamflow.coredb.coredb import CoreDB
from foamflow.coredb.region_db import RegionDB
from foamflow.openfoam.file_system import FileSystem
import foamflow.coredb.libdb as xml


class _PhaseCombustionBase(DictionaryFile):
    _ELEMENT = ''
    _OBJECT = ''

    def __init__(self, rname: str, phase_name: str):
        super().__init__(FileSystem.caseRoot(), self.constantLocation(rname),
                         f'{self._OBJECT}.{phase_name}')
        self._rname = rname
        self._phase_name = phase_name
        self._db = CoreDB()

    def _element(self):
        base = (RegionDB.getXPath(self._rname)
                + '/phaseInteractions/interactionModels/eulerEuler')
        if not self._db.exists(base + '/' + self._ELEMENT):
            return None
        from foamflow.openfoam.feature_availability import should_emit_feature
        if not should_emit_feature(
                self._db, 'per_phase_sources', True,
                model_name='perPhaseSources'):
            return None
        for el in self._db.getElements(base + '/' + self._ELEMENT):
            if el.get('phase') == self._phase_name:
                return el
        return None

    @staticmethod
    def _num(value):
        try:
            return float(value)
        except (TypeError, ValueError):
            return value

    @staticmethod
    def _text(el, tag):
        """Null-safe read of a child element's text. ``libdb.getText`` calls
        ``.text`` on the found element and raises AttributeError when the child
        is absent; every caller here expects ``None`` so a ``or <default>``
        fallback applies (a structured phaseChemistry/phaseCombustion element
        may legitimately omit optional children such as odeSolver)."""
        child = xml.getElement(el, tag)
        return child.text if child is not None else None


class PhaseCombustionProperties(_PhaseCombustionBase):
    """constant/combustionProperties.<phase>: the combustion model + its coeffs."""
    _ELEMENT = "phaseCombustion"
    _OBJECT = "combustionProperties"

    def build(self):
        if self._data is not None:
            return self
        el = self._element()
        if el is None:
            return self
        model = self._text(el, 'model') or 'PaSR'
        self._data = {'combustionModel': model}
        if model == 'PaSR':
            self._data['PaSRCoeffs'] = {'Cmix': self._num(self._text(el, 'Cmix') or '1.0')}
        elif model == 'EDC':
            self._data['EDCCoeffs'] = {'Cmix': self._num(self._text(el, 'Cmix') or '1.0')}
        return self


class PhaseChemistryProperties(_PhaseCombustionBase):
    """constant/chemistryProperties.<phase>: chemistry solver + ODE coeffs +
    ``#include "reactions.<phase>"``."""
    _ELEMENT = "phaseChemistry"
    _OBJECT = "chemistryProperties"

    def build(self):
        if self._data is not None:
            return self
        el = self._element()
        if el is None:
            return self
        self._include = (self._text(el, 'reactionsInclude') or '').strip()
        self._data = {
            'chemistryType': {'solver': self._text(el, 'solver') or 'EulerImplicit'},
            'chemistry': self._text(el, 'chemistry') or 'on',
            'initialChemicalTimeStep': self._num(self._text(el, 'initialChemicalTimeStep') or '1e-07'),
        }
        solver = self._data['chemistryType']['solver']
        if solver == 'EulerImplicit':
            self._data['EulerImplicitCoeffs'] = {
                'cTauChem': self._num(self._text(el, 'cTauChem') or '1')}
        self._data['odeCoeffs'] = {
            # FF-0083. Was 'Rosenbrock43', which v13's ODESolver table does
            # not register -- the Rosenbrock family is 12/23/34 -- so a phase
            # whose chemistry solver is `ode` died in ODESolverNew.C with the
            # valid list. The block is dead under the EulerImplicit default at
            # :92, which is why every generated case survived it, but `ode` is
            # GUI-reachable through fvmodel_editor and the validator accepts it.
            # Rosenbrock34 is what the other chemistry writer already defaults
            # to (chemistry_properties.py), so the two now agree.
            'solver': self._text(el, 'odeSolver') or 'Rosenbrock34',
            'absTol': self._num(self._text(el, 'absTol') or '1e-8'),
            'relTol': self._num(self._text(el, 'relTol') or '0.01'),
        }
        return self

    def write(self):
        super().write()
        if getattr(self, '_include', '') and self._data:
            with open(self.fullPath(), 'a') as f:
                f.write(f'\n#include "{self._include}"\n')
