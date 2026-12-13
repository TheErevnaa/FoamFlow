# -*- coding: utf-8 -*-
"""Solver algorithm and pressure mode (work package S1-4): the Solver
Algorithm dialog (foamflow/view/setup/models/solver_type_dialog.py).

``models.solver_algorithm.get``  -- {algorithm, pressure_mode}.
``models.solver_algorithm.plan`` -- what a save would do first: whether it
    changes the algorithm, what it switches on (compressible, energy) and
    whether it needs ``confirm`` (the dialog's question).
``models.solver_algorithm.save`` -- the dialog's OK, in one transaction:

* algorithm unchanged: only the pressure mode is written;
* a switch to density_based needs ``confirm=True``; it switches on
  compressible flow and the energy model when they are off, sets the
  algorithm (which applies the shockFluid scheme defaults), writes the
  pressure mode, forces transient time stepping and sets the maximum Courant
  number to 0.5;
* a switch back to pressure_based writes only the algorithm and pressure mode (one-way, FF-0298);
* pressure mode '' means "derive it": the stored leaf is removed.
"""
from __future__ import annotations

import logging

from ..errors import ConfirmRequired, FieldError, PersistenceFailed, ValidationFailed
from ..operations import Operation, Param
from ..save_rules import carries as _carries

logger = logging.getLogger(__name__)

ALGORITHMS = ('pressure_based', 'density_based')
PRESSURE_MODES = ('', 'p', 'p_rgh', 'ph_rgh')   # FF-0872: '' (derived) + the schema enumeration
MAX_COURANT_XPATH = '/runCalculation/runConditions/maxCourantNumber'


def _algorithm(value):
    from foamflow.coredb.general_db import SolverAlgorithm
    try:
        return SolverAlgorithm(value)
    except ValueError:
        raise ValidationFailed(errors=[FieldError('algorithm', 'not_a_choice',
                                                  f'{value!r} is not one of {", ".join(_choices())}')]) from None


def _choices():
    from foamflow.coredb.general_db import SolverAlgorithm
    return [a.value for a in SolverAlgorithm]


def get() -> dict:
    from foamflow.coredb import coredb
    from foamflow.coredb.general_db import GeneralDB
    try:
        mode = coredb.CoreDB().getValue('/models/pressureMode')
    except LookupError:
        mode = ''
    return {'algorithm': GeneralDB.getSolverAlgorithm().value, 'pressure_mode': mode or ''}


def plan(algorithm) -> dict:
    from foamflow.coredb.general_db import GeneralDB, SolverAlgorithm
    from foamflow.coredb.models_db import ModelsDB
    new = _algorithm(algorithm)
    changes = new != GeneralDB.getSolverAlgorithm()
    auto = []
    if changes and new == SolverAlgorithm.DENSITY_BASED:
        if not GeneralDB.isCompressible():
            auto.append('compressible')
        if not ModelsDB.isEnergyModelOn():
            auto.append('energy')
    return {'changes_algorithm': changes, 'auto_enable': auto,
            'confirm_required': changes and new == SolverAlgorithm.DENSITY_BASED}


# FF-0859: a switch to density_based (shockFluid, which builds no MRF) is judged here as by the General save
@_carries('models.solver_algorithm.save', 'U-O2-MRF')
def save(algorithm=None, pressure_mode=None, confirm=False) -> dict:
    from foamflow.coredb import coredb
    from foamflow.coredb.general_db import GeneralDB, SolverAlgorithm
    from foamflow.coredb.models_db import ModelsDB
    current = GeneralDB.getSolverAlgorithm()
    new = current if algorithm is None else _algorithm(algorithm)
    db = coredb.CoreDB()
    if new == current:
        # FA-A34-2: a Pressure Mode change alone is still saved.
        _write_pressure_mode(db, pressure_mode)   # FF-0295: None (left out) keeps the stored mode
        return {'algorithm': new.value, 'auto_enabled': []}
    density = new == SolverAlgorithm.DENSITY_BASED
    if density and not confirm:
        # FF-0872: the confirmation contract of the other confirmed ops (operation + plan_op)
        raise ConfirmRequired('a switch to density_based changes the numerics and must be confirmed: '
                              'resend with confirm=true', operation='models.solver_algorithm.save',
                              plan_op='models.solver_algorithm.plan', reason='confirmation_required',
                              plan=plan(new.value))
    auto = []
    if density:
        if not GeneralDB.isCompressible():
            GeneralDB.setFlowType(compressible=True, db=db)
            auto.append('compressible')
        if not ModelsDB.isEnergyModelOn():
            ModelsDB.setEnergyModel(enabled=True, db=db)
            auto.append('energy')
    GeneralDB.setSolverAlgorithm(new, db)  # FA-A23-5: applies the shockFluid scheme defaults
    _write_pressure_mode(db, pressure_mode)
    if density:
        db.setValue(GeneralDB.GENERAL_XPATH + '/timeTransient', 'true')
        try:
            db.setValue(MAX_COURANT_XPATH, '0.5')
        except Exception as e:  # noqa: BLE001 - FF-0297: refuses the whole switch (the transaction rolls back)
            raise PersistenceFailed(f'the maximum Courant number 0.5 could not be written: {e}', cause=e) from e
    return {'algorithm': new.value, 'auto_enabled': auto}


def _write_pressure_mode(db, mode):
    if mode:
        if not db.exists('/models/pressureMode'):
            db.addElementFromString('/models', '<pressureMode xmlns="https://foamflow.org"/>')
        db.setValue('/models/pressureMode', mode)
    elif db.exists('/models/pressureMode'):
        # "Automatic" means derive it: the stored override goes. Writing "" is
        # not an option: the element is enumerated p|p_rgh|ph_rgh.
        db.removeElement('/models/pressureMode')


def operations() -> list:
    src = 'foamflow/view/setup/models/solver_type_dialog.py SolverTypeDialog'
    return [
        Operation('models.solver_algorithm.get', 'models', get, (), result='object', errors=('no_case',),
                  description='{algorithm, pressure_mode}: the stored solver algorithm and pressure mode '
                              "('' = derived)", source=src + '._load'),
        Operation('models.solver_algorithm.plan', 'models', plan,
                  (Param('algorithm', 'string', choices=ALGORITHMS, description='the algorithm to switch to'),),
                  result='object', errors=('validation_failed', 'no_case'),
                  description='{changes_algorithm, auto_enable: [compressible|energy], confirm_required}: '
                              'what models.solver_algorithm.save would do (density_based is one-way)', source=src + '._accept'),
        Operation('models.solver_algorithm.save', 'models', save,
                  (Param('algorithm', 'string', required=False, nullable=True, choices=ALGORITHMS,
                         description='pressure_based or density_based; left out keeps it'),
                   Param('pressure_mode', 'string', required=False, default=None, nullable=True,
                         choices=PRESSURE_MODES,       # FF-0872: refused at bind, not by the store
                         description="pressure working variable: '' (derived, removes the stored mode), p, "
                                     "p_rgh or ph_rgh (the store refuses any other); left out keeps it"),
                   Param('confirm', 'boolean', required=False, default=False,
                         description='required for a switch to density_based')),
                  result='object',
                  errors=('validation_failed', 'confirm_required', 'no_case', 'persistence_failed'),   # FF-0872
                  description='{algorithm, auto_enabled}: the solver algorithm, its prerequisites and the '
                              'pressure mode in one transaction. One-way: density_based turns on compressible, energy, '
                              'transient and Co 0.5; switching back turns none of them off',
                  writes=True, transaction='command', source=src + '._accept'),
    ]


# FF-0295: pressure_mode None (left out) keeps the stored mode, so an empty save is
# the unchanged dialog (which now sends the stored mode back) and writes nothing.
_write_pressure_mode_always = _write_pressure_mode


def _write_pressure_mode(db, mode):     # noqa: F811
    if mode is None:
        return
    _write_pressure_mode_always(db, mode)


_write_pressure_mode.__wrapped__ = _write_pressure_mode_always
