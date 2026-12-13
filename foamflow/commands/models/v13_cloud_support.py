# -*- coding: utf-8 -*-
"""T9-W3: the OpenFOAM v13 support table (foamflow/openfoam/v13_support.py, kind ``cloud_type``)
read by the particle (DPM) operations.

Rows of kind ``cloud_type``:

* ``v13_cloud:<type>`` per solver module: the v13 Lagrangian clouds (src/Lagrangian/cloud/clouds/)
  and the carrier they couple to. kinematicParticle / kinematicParcel derive from
  coupledToIncompressibleFluid (kinematicParticle.H:60, kinematicParcel.H:69), particle / parcel
  from coupledToFluid (particle.H:58, parcel.H:71: the carrier density from a ``rho`` field or a
  basicThermo, coupledToFluid.C:43-60).
* ``legacy_cloud:<type>`` (module ``*``): the parcel clouds of src/lagrangian/parcel.
* ``dpm_submodel:<name>`` (module ``*``): the parcel-cloud submodels the dialog offers.

One decider: ``models.dpm.offered`` (this module's :func:`offered`) answers which cloud types and
submodels the case's solver module accepts, with the table's reason for each refused one; the DPM
dialog's Cloud Type combo shows that answer (DPM_dialog.py tail ``_populate_cloud_types``), and
``models.dpm.save`` / generation refuse a stored refused pair through
lagrangian_validation_service.carrier_message, whose verdict is read here.

An unknown module, or a pair the table holds as unverified, is never refused
(v13_support.is_supported: unknown = supported).
"""
from __future__ import annotations

from typing import Optional

KIND = 'cloud_type'
V13_FRAMEWORK = 'v13Lagrangian'
LEGACY_FRAMEWORK = 'legacyCloudProperties'
CATEGORY_BY_FRAMEWORK = {V13_FRAMEWORK: 'v13_cloud', LEGACY_FRAMEWORK: 'legacy_cloud'}
SUBMODEL_CATEGORY = 'dpm_submodel'


def carrier_module() -> Optional[str]:
    """The v13 solver module that carries the clouds (None = unknown or multi-region): the module
    the cloud save and generation rules judge (lagrangian_validation_service.carrier_solver_module)."""
    from foamflow.openfoam.v13.services.lagrangian_validation_service import carrier_solver_module
    return carrier_solver_module() or None


def row_name(framework: str, cloud_type: str) -> str:
    return f"{CATEGORY_BY_FRAMEWORK.get(framework, 'legacy_cloud')}:{cloud_type}"


def refusal(cloud_type: str, framework: str = V13_FRAMEWORK, module: Optional[str] = None) -> str:
    """The table's reason (with its v13 citation) why ``cloud_type`` is not accepted on the carrier
    module; '' when the table accepts it (or does not know it)."""
    from foamflow.openfoam import v13_support
    if module is None:
        module = carrier_module()
    if not module:
        return ''
    return v13_support.refusal_reason(KIND, module, row_name(framework, cloud_type))


def submodel_refusal(name: str, module: Optional[str] = None) -> str:
    """The table's reason why parcel-cloud submodel ``name`` is not accepted ('' = accepted)."""
    from foamflow.openfoam import v13_support
    if module is None:
        module = carrier_module()
    return v13_support.refusal_reason(KIND, module or '*', f'{SUBMODEL_CATEGORY}:{name}')


def cloud_types(framework: str) -> list:
    """The cloud types of ``framework`` the product knows (registry order)."""
    from foamflow.openfoam.v13.lagrangian_registry import LagrangianRegistry
    reg = LagrangianRegistry()
    if framework == V13_FRAMEWORK:
        return list(reg.get_v13_cloud_types())
    return list(reg.get_cloud_types())


def submodels() -> list:
    """The parcel-cloud submodel names the table holds rows for (table order)."""
    from foamflow.openfoam import v13_support
    return [r.value for r in v13_support.rows() if r.kind == KIND and r.category == SUBMODEL_CATEGORY
            and r.module == '*']


def offered_cloud_types(framework: str, module: Optional[str] = None) -> list:
    """``cloud_types(framework)`` without the ones the table refuses on the carrier module."""
    if module is None:
        module = carrier_module()
    return [t for t in cloud_types(framework) if not refusal(t, framework, module)]


def offered(module: Optional[str] = None) -> dict:
    """``models.dpm.offered``: per framework the cloud types offered on the carrier module, the
    refused ones with the table's reason, and the same for the parcel-cloud submodels."""
    if module is None:
        module = carrier_module()
    out = {'module': module or '', 'cloud_types': {}, 'refused_cloud_types': {}}
    for fw in (V13_FRAMEWORK, LEGACY_FRAMEWORK):
        types = cloud_types(fw)
        reasons = {t: refusal(t, fw, module) for t in types}
        out['cloud_types'][fw] = [t for t in types if not reasons[t]]
        out['refused_cloud_types'][fw] = {t: r for t, r in reasons.items() if r}
    subs = {n: submodel_refusal(n, module) for n in submodels()}
    out['submodels'] = [n for n, r in subs.items() if not r]
    out['refused_submodels'] = {n: r for n, r in subs.items() if r}
    return out


def operation():
    from ..operations import Operation
    return Operation(
        'models.dpm.offered', 'models', offered, (), result='object', errors=('no_case',),
        description='{module, cloud_types: {framework: [type]}, refused_cloud_types: {framework: {type: '
                    'reason}}, submodels, refused_submodels}: the cloud types and parcel-cloud submodels the '
                    "case's OpenFOAM 13 solver module accepts (v13 support table, kind cloud_type)",
        source='foamflow/view/setup/models/DPM/DPM_dialog.py DPMDialog._populate_cloud_types')


__all__ = ['KIND', 'V13_FRAMEWORK', 'LEGACY_FRAMEWORK', 'carrier_module', 'row_name', 'refusal',
           'submodel_refusal', 'cloud_types', 'submodels', 'offered_cloud_types', 'offered', 'operation']
