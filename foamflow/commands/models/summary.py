# -*- coding: utf-8 -*-
"""The Models page (work package S1-6 part B,
``foamflow/view/setup/models/models_page.py``): what each model row says and
which read opens the row's editor.

``models.summary``  ``{model key: {..., 'editor': read op or None}}``: the
                    values each row of the page words (the page keeps the
                    words; this gives the values), one model when ``model`` is
                    given. The page writes nothing of its own; each editor saves
                    through its own route.
"""
from __future__ import annotations

import logging

from ..errors import FieldError, ValidationFailed

logger = logging.getLogger(__name__)

# the read that answers what each row's editor opens with (None: no route yet in this family)
EDITORS = {
    'turbulence': 'models.turbulence.get', 'energy': 'models.energy.get', 'multiphase': None,
    'species_combustion': 'models.species_combustion.get', 'dpm': 'models.dpm.get', 'scalars': 'models.user_defined_scalars.list',
    'radiation': 'models.radiation.get', 'film': None, 'structural': 'models.structural.get',
    'solidification': 'models.solidification.get',
}
MODELS = tuple(EDITORS)


def _turbulence(db) -> dict:
    from foamflow.coredb.turbulence_model_db import TurbulenceModelsDB
    try:
        key = TurbulenceModelsDB.getModelKey()
        from foamflow.openfoam.v13.turbulence_registry import TurbulenceRegistry
        entry = TurbulenceRegistry.instance().get_model(key)
        return {'model': key, 'label': entry.label if entry is not None else key}
    except Exception:
        value = str(TurbulenceModelsDB.getModel().value)
        return {'model': value, 'label': value}


def _dpm(db) -> dict:
    try:
        from foamflow.base.model.DPM_model import DPMModelManager
        ptype = DPMModelManager.properties().particleType
        return {'particle_type': getattr(ptype, 'value', ptype)}
    except Exception:
        logger.exception('Failed to load DPM model properties')
        return {'particle_type': None}


def _structural(db) -> dict:
    # FA-A42-6: Structural is not offered on a multi-region case; the row
    # follows the dialog's rule (RegionDB.isMultiRegion()) and the writer.
    from foamflow.coredb.region_db import RegionDB
    return {'structural': db.getValue('/models/structuralModels/analysisType') == 'structural'
            and not RegionDB.isMultiRegion()}


def _part(model: str, db) -> dict:
    from foamflow.coredb.models_db import ModelsDB
    if model == 'turbulence':
        out = _turbulence(db)
    elif model == 'energy':
        out = {'on': ModelsDB.isEnergyModelOn()}
    elif model == 'multiphase':
        out = _mrmp_multiphase_summary()
    elif model == 'species_combustion':
        from foamflow.coredb.species_combustion_model_db import SpeciesCombustionModelDB
        out = {'workflow': SpeciesCombustionModelDB.getWorkflowType()}
    elif model == 'dpm':
        out = _dpm(db)
    elif model == 'scalars':
        from foamflow.coredb.scalar_model_db import UserDefinedScalarsDB
        out = {'defined': bool(UserDefinedScalarsDB.hasDefined())}
    elif model == 'radiation':
        out = {'model': getattr(ModelsDB.getRadiationModel(), 'value', None)}
    elif model == 'film':
        out = {'model': getattr(ModelsDB.getFilmModel(), 'value', None)}
    elif model == 'structural':
        out = _structural(db)
    else:
        from foamflow.coredb.solidification_db import SolidificationDB
        out = {'enabled': sum(1 for e in SolidificationDB.entries() if e.enabled)}
    out['editor'] = EDITORS[model]
    return out


def summary(model: str = None) -> dict:
    from ..transaction import require_case
    db = require_case()
    if model is not None and model not in MODELS:
        msg = f'model: {model!r} is not one of {", ".join(MODELS)}'
        raise ValidationFailed(msg, errors=[FieldError('model', 'not_a_choice', msg, reason='choice_refused')])
    return {m: _part(m, db) for m in ((model,) if model else MODELS)}


def operations() -> list:
    from ..operations import Operation, Param
    return [
        Operation('models.summary', 'models', summary,
                  (Param('model', 'string', required=False, nullable=True, choices=MODELS,
                         description='one model (left out: every model of the page)'),),
                  result='object', errors=('validation_failed', 'no_case'),
                  description='{model: {values the row words..., editor}}: turbulence {model, label}, energy '
                              '{on}, multiphase {model}, species_combustion {workflow}, dpm {particle_type}, '
                              'scalars {defined}, radiation {model}, film {model}, structural {structural}, '
                              'solidification {enabled}; editor is the read its editor opens with',
                  source='foamflow/view/setup/models/models_page.py ModelsPage (row texts)'),
    ]


# R3 / FF-0342 (owner decision 2026-11-19): species_combustion also says whether the New Project wizard
# recorded the Species Model page's Include (/models/speciesRequested, optional): the Models page's
# Species & Combustion row then asks for the setup while the workflow is off. Appended so no
# register-cited line moves.
_part_local = _part


def _part(model: str, db) -> dict:  # noqa: F811 - R3 / FF-0342, see above
    out = _part_local(model, db)
    if model == 'species_combustion':
        xpath = '/models/speciesRequested'
        out['requested'] = bool(db.exists(xpath)) and db.getValue(xpath) == 'true'
    return out


# ---- MRMP / FF-0841 (lane C): the multiphase summary reads the regions --------------------------------------
# The model is stored per region (regions/region/multiphase); the summary's 'model' is the case answer: the
# model of the first region that runs one, 'off' when none (the same answer the retired project-wide read gave).
# Appended so no cited line moves.
def _mrmp_multiphase_summary() -> dict:
    from foamflow.coredb.region_db import RegionDB
    regions = RegionDB.multiphaseRegions()
    return {'model': RegionDB.getMultiphaseModel(regions[0]).value if regions else 'off'}


# ---- FF-0769: a multi-region case is structural when a region runs solidDisplacement -----------------------------
_structural_before_ff0769 = _structural


def _structural(db) -> dict:  # noqa: F811
    from foamflow.coredb.region_db import RegionDB
    if not RegionDB.isMultiRegion():
        return dict(_structural_before_ff0769(db), multi_region=False, regions=[], count=0)
    from foamflow.coredb.structural_db import StructuralDB
    regions = list(StructuralDB.structuralRegions(db))
    # the Models page words a multi-region case "Per region (N structural)" (lane B)
    return {'structural': bool(regions), 'multi_region': True, 'regions': regions, 'count': len(regions)}


_structural.__wrapped__ = _structural_before_ff0769


def _ff0769_summary_operation(op):
    import dataclasses
    return dataclasses.replace(op, description=op.description.replace(
        'structural {structural}', 'structural {structural, multi_region, regions (the regions that run '
        'solidDisplacement in a multi-region case), count}'))


_operations_before_ff0769 = operations


def operations() -> list:  # noqa: F811 - FF-0769: the structural row per region
    return [_ff0769_summary_operation(op) if op.id == 'models.summary' else op for op in _operations_before_ff0769()]


operations.__wrapped__ = _operations_before_ff0769
