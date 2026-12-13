# -*- coding: utf-8 -*-
"""Rules of the Advanced dialog of the Numerical Conditions page
(``solution/numerical_conditions/advanced_dialog.py``, work package S4-2), as
plain functions. The dialog and the operations (``advanced_ops.py``) call the
same functions.

The dialog holds five limit boxes, the automatic-limits box, the user-defined
scalar box, nine collateral-field boxes and twelve expert boxes that become the
trailing ``/models/fvModels`` leaves. Its Flow / Energy / energy-term boxes are
hidden and saved nowhere (FA-RG-5, FA-RG-6), so they are not here.

``values`` is a plain dict of the boxes (texts and booleans, keys below).

OK does this, in this order:

1. the two YAML boxes that must list entries are checked (``fv_yaml_refusal``);
   a refusal writes nothing at all;
2. the batch writer takes ``steps`` (limits, user-defined scalar box when a
   scalar exists, the nine collateral fields, the automatic-limits switch),
   and a store refusal of any of them writes nothing;
3. only then the expert leaves are written (``write_fv_models``): a leaf is
   written, trimmed (FF-0405), when it is not blank or already exists and
   differs from the stored text (FF-0404), created at its schema place.
"""
from __future__ import annotations

from ..inputs import _steps

BASE = '/models/fvModels'
# Declared order of the trailing fvModels leaves. A created element must be placed here, not appended.
FVMODELS_TAIL_ORDER = ('limitPressureMin', 'limitPressureMax', 'limitTemperaturePhases',
                       'wallBoilingModels', 'boundFields', 'fixedTemperatureSources',
                       'limitMagFields', 'patchMeanVelocityForces',
                       'limitPressureName', 'limitPressureMaxFactor',
                       'zeroDimensionalPressureName', 'zeroDimensionalDensityName',
                       'meanVelocityForceFieldName')

# key -> (leaf under .../advanced/limits, label)
LIMITS = {
    'minimum_static_temperature': ('minimumStaticTemperature', 'Minimum Static Temperature'),
    'maximum_static_temperature': ('maximumStaticTemperature', 'Maximum Static Temperature'),
    'minimum_pressure_factor': ('minimumPressureFactor', 'Minimum Pressure Factor'),
    'maximum_pressure_factor': ('maximumPressureFactor', 'Maximum Pressure Factor'),
    'maximum_viscosity_ratio': ('maximumViscosityRatio', 'Maximum Viscosity Ratio'),
}
# key -> (leaf under .../advanced/collateralFields, label)
COLLATERAL = {
    'collateral_age': ('age', 'Age Collateral Field'),
    'collateral_heat_transfer_coefficient': ('heatTransferCoefficient', 'Heat Transfer Coefficient Collateral Field'),
    'collateral_mach_number': ('machNumber', 'Mach Number Collateral Field'),
    'collateral_q': ('q', 'Dynamic Pressure Collateral Field'),
    'collateral_total_pressure': ('totalPressure', 'Total Pressure Collateral Field'),
    'collateral_vorticity': ('vorticity', 'Vorticity Collateral Field'),
    'collateral_wall_heat_flux': ('wallHeatFlux', 'Wall Heat Flux Collateral Field'),
    'collateral_wall_shear_stress': ('wallShearStress', 'Wall Shear Stress Collateral Field'),
    'collateral_wall_y_plus': ('wallYPlus', 'Wall Y Plus Collateral Field'),
}
# key -> fvModels leaf, in the order OK writes them
FV_LEAVES = {
    'limit_pressure_min': 'limitPressureMin',
    'limit_pressure_max': 'limitPressureMax',
    'limit_temperature_phases': 'limitTemperaturePhases',
    'bound_fields': 'boundFields',
    'fixed_temperature_sources': 'fixedTemperatureSources',
    'limit_mag_fields': 'limitMagFields',
    'patch_mean_velocity_forces': 'patchMeanVelocityForces',
    'limit_pressure_name': 'limitPressureName',
    'limit_pressure_max_factor': 'limitPressureMaxFactor',
    'zero_dimensional_pressure_name': 'zeroDimensionalPressureName',
    'zero_dimensional_density_name': 'zeroDimensionalDensityName',
    'mean_velocity_force_field_name': 'meanVelocityForceFieldName',
}
TEXT_KEYS = tuple(LIMITS) + tuple(FV_LEAVES)
BOOL_KEYS = ('auto_limits', 'equation_uds') + tuple(COLLATERAL)
KEYS = TEXT_KEYS + BOOL_KEYS
# boxes the dialog disables, and the case fact that enables each
EDITABLE_KEYS = ('equation_uds', 'collateral_age', 'collateral_heat_transfer_coefficient', 'collateral_mach_number')

LABELS = {'limit_mag_fields': 'Magnitude Limits (YAML)',
          'patch_mean_velocity_forces': 'Patch Mean Velocity Forces (YAML)'}
# FA-A07-7: the YAML boxes are checked at entry, so text the writer would drop is refused with a message.
# Keys OpenFOAM 13 requires: limitMag field, max (src/fvConstraints/limitMag/limitMag.C:49-50);
# patchMeanVelocityForce patch (patchMeanVelocityForce.C:52) and Ubar (meanVelocityForce.C:55).
FV_YAML_REQUIRED = {'limit_mag_fields': ('field', 'max'), 'patch_mean_velocity_forces': ('patch', 'Ubar')}


def _xpath() -> str:
    from foamflow.coredb.numerical_db import NumericalDB
    return NumericalDB.NUMERICAL_CONDITIONS_XPATH + '/advanced'


def editable(db=None) -> dict:
    """Which of the boxes the dialog keeps enabled: the user-defined scalar box needs a scalar, Age a steady
    case, Heat Transfer Coefficient and Mach Number an energy equation."""
    from foamflow.coredb.general_db import GeneralDB
    from foamflow.coredb.models_db import ModelsDB
    from foamflow.coredb.scalar_model_db import UserDefinedScalarsDB
    energy = ModelsDB.isEnergyModelOn()
    return {'equation_uds': bool(UserDefinedScalarsDB.hasDefined()),
            'collateral_age': not GeneralDB.isTimeTransient(),
            'collateral_heat_transfer_coefficient': bool(energy), 'collateral_mach_number': bool(energy)}


def read(db) -> dict:
    """The boxes as the dialog opens them."""
    from foamflow.coredb.write_switches import isOn
    xpath = _xpath()
    out = {}
    for key, (leaf, _label) in LIMITS.items():
        out[key] = db.getValue(f'{xpath}/limits/{leaf}')
    for key, tag in FV_LEAVES.items():
        try:
            out[key] = db.getValue(f'{BASE}/{tag}') or ''
        except LookupError:
            out[key] = ''
    out['auto_limits'] = isOn(db, 'autoLimits')
    out['equation_uds'] = db.getBool(xpath + '/equations/UDS')
    for key, (leaf, _label) in COLLATERAL.items():
        out[key] = db.getBool(f'{xpath}/collateralFields/{leaf}')
    return out


def fv_yaml_refusal(values, names=None, tr=None):
    """The first check of the two YAML boxes OK fails: ``(key, code, message)``, or None. ``names`` gives
    the boxes' captions as the window shows them, ``tr`` translates a message."""
    import yaml
    tr = tr or (lambda s: s)
    names = names or {}
    for key, needs in FV_YAML_REQUIRED.items():
        text = (values.get(key) or '').strip()
        if not text:
            continue
        name = names.get(key) or LABELS[key]
        try:
            value = yaml.safe_load(text)
        except yaml.YAMLError as e:
            return key, 'invalid_yaml', tr('{0}: the text is not valid YAML ({1}).').format(
                name, str(e).splitlines()[0])
        if not isinstance(value, list) or not value:
            return key, 'not_a_list', tr('{0}: enter a list of entries, e.g. [{{{1}}}].').format(
                name, ', '.join(f'{k}: ...' for k in needs))
        for i, entry in enumerate(value, 1):
            missing = [k for k in needs if not isinstance(entry, dict) or entry.get(k) in (None, '')]
            if missing:
                return key, 'missing_key', tr('{0}: entry {1} needs {2}.').format(name, i, ', '.join(missing))
            if key == 'patch_mean_velocity_forces' and not (
                    isinstance(entry['Ubar'], (list, tuple)) and len(entry['Ubar']) == 3):
                return key, 'bad_ubar', tr('{0}: entry {1}: Ubar must be a vector [x, y, z].').format(name, i)
    return None


class _Steps:
    """A batch writer that records ``_steps`` instead of writing (for ``write_switches.queueSave``)."""

    def __init__(self):
        self.steps = []

    def append(self, xpath, value, label):
        self.steps.append(_steps.setValue(xpath, value, label))

    def removeElement(self, xpath):
        self.steps.append(_steps.remove(xpath))

    def addElement(self, xpath, element, label=None):
        self.steps.append(_steps.add(xpath, element, label))


def _bool_text(value) -> str:
    from foamflow.coredb.coredb_writer import boolToDBText
    return boolToDBText(bool(value))


def steps(db, values, tr=None) -> list:
    """OK's first write, for the batch writer: limits, the user-defined scalar box when a scalar is defined,
    the collateral fields and the automatic-limits switch."""
    from foamflow.coredb.scalar_model_db import UserDefinedScalarsDB
    from foamflow.coredb.write_switches import queueSave
    tr = tr or (lambda s: s)
    xpath = _xpath()
    out = [_steps.setValue(f'{xpath}/limits/{leaf}', values[key], tr(label)) for key, (leaf, label) in LIMITS.items()]
    if UserDefinedScalarsDB.hasDefined():
        out.append(_steps.setValue(xpath + '/equations/UDS', _bool_text(values['equation_uds']),
                                   tr('User-defined Scalars Equation')))
    for key, (leaf, label) in COLLATERAL.items():
        out.append(_steps.setValue(f'{xpath}/collateralFields/{leaf}', _bool_text(values[key]), tr(label)))
    rec = _Steps()
    queueSave(rec, tr('Write Automatic Limits'), autoLimits=bool(values['auto_limits']))
    return out + rec.steps


def insert_fv_models_leaf(db, base, tag):
    """Create <tag> under <base> at its declared schema position."""
    from lxml import etree
    ns = 'https://foamflow.org'
    try:
        parent = db.getElement(base)
    except Exception:
        db.addElementFromString(base, f'<{tag} xmlns="{ns}"/>')
        return
    element = etree.SubElement(etree.Element('tmp'), f'{{{ns}}}{tag}')
    element.text = ''
    order = FVMODELS_TAIL_ORDER
    try:
        after = order.index(tag)
    except ValueError:
        parent.append(element)
        return
    for child in parent:
        name = etree.QName(child).localname
        if name in order and order.index(name) > after:
            child.addprevious(element)
            return
    parent.append(element)


def apply_fv_models(db, values) -> None:
    """OK's second write, in the caller's open transaction: the expert leaves."""
    for key, tag in FV_LEAVES.items():
        path = f'{BASE}/{tag}'
        text = values[key]
        if text.strip() or db.exists(path):
            if not db.exists(path):
                # Create at the element's SCHEMA POSITION, not by appending. These are declared in a fixed
                # order at the end of the fvModels sequence, so a document that already carries a LATER one
                # rejects an appended earlier one (five wallBoiling cases generated no configuration at all
                # because limitPressureMin was appended after boundFields).
                insert_fv_models_leaf(db, BASE, tag)
            db.setValue(path, text)


def write_fv_models(values) -> None:
    """OK's second write in a transaction of its own (the dialog, after its first write succeeded)."""
    from foamflow.coredb import coredb
    with coredb.CoreDB() as db:
        apply_fv_models(db, values)


__all__ = ['BASE', 'FVMODELS_TAIL_ORDER', 'LIMITS', 'COLLATERAL', 'FV_LEAVES', 'TEXT_KEYS', 'BOOL_KEYS', 'KEYS',
           'EDITABLE_KEYS', 'LABELS', 'FV_YAML_REQUIRED', 'editable', 'read', 'fv_yaml_refusal', 'steps',
           'insert_fv_models_leaf', 'apply_fv_models', 'write_fv_models']


# ----------------------------------------------------------------------------- SH-015 (the limit boxes)
def limits_refusal(values, tr=None):
    """The first limit box OK refuses: ``(key, code, message)`` or None. A limit is a finite number of
    0 or more (a factor, a ratio, a temperature in K); ``$name`` (a batch parameter) and text that is not
    a number are left to the store, which names them. The command checks this; the dialog has no check of
    its own: its OK runs the command and shows this refusal (recorded in c_max_factor_negative)."""
    import math
    tr = tr or (lambda s: s)
    for key, (_leaf, label) in LIMITS.items():
        text = str(values.get(key) if values.get(key) is not None else '').strip()
        if not text or text.startswith('$'):
            continue
        try:
            number = float(text)
        except ValueError:
            continue
        if not math.isfinite(number):
            return key, 'not_a_number', tr('{0}: enter a finite number.').format(tr(label))
        if number < 0:
            return key, 'out_of_range', tr('{0}: enter a number of 0 or more.').format(tr(label))
    return None


__all__ = __all__ + ['limits_refusal']


# ----------------------------------------------------------------------------- FF-0353 / FF-0354
# The Fixed Temperature Sources text is checked with the YAML boxes: a zone generator
# with short or non-number coordinates, or a temperature that is not a number, is
# refused (it was sliced or stored as text).
_fv_yaml_refusal_without_sources = fv_yaml_refusal


def fv_yaml_refusal(values, names=None, tr=None):     # noqa: F811
    bad = _fv_yaml_refusal_without_sources(values, names, tr)
    if bad:
        return bad
    from .fixed_temperature import text_refusal
    tr = tr or (lambda s: s)
    found = _source_refusal((values.get('fixed_temperature_sources') or '').strip(), text_refusal)
    if found:
        _i, _key, code, message = found
        name = (names or {}).get('fixed_temperature_sources') or 'Fixed Temperature Sources'
        return 'fixed_temperature_sources', code, tr('{0}: {1}.').format(name, message)
    return None


fv_yaml_refusal.__wrapped__ = _fv_yaml_refusal_without_sources


# ----------------------------------------------------------------------------- FF-0404 / FF-0405
# The expert leaves are stored trimmed (the boxes are one-line texts; padding is
# not part of the entry), and a leaf whose trimmed text is the stored one is not
# written again: an unedited block (the fixed temperature sources) stays
# byte-identical. apply_fv_models above keeps its place (lines cited by the
# register); this one replaces it for every caller (write_fv_models looks it up).
_apply_fv_models_as_typed = apply_fv_models


def apply_fv_models(db, values) -> None:     # noqa: F811
    """OK's second write, in the caller's open transaction: the expert leaves."""
    for key, tag in FV_LEAVES.items():
        path = f'{BASE}/{tag}'
        text = (values[key] or '').strip()
        exists = db.exists(path)
        if not text and not exists:
            continue
        if exists and (db.getValue(path) or '').strip() == text:
            continue                                  # unchanged: written back as it is (FF-0404)
        if not exists:
            # Create at the element's SCHEMA POSITION, not by appending (see the version above).
            insert_fv_models_leaf(db, BASE, tag)
        db.setValue(path, text)


apply_fv_models.__wrapped__ = _apply_fv_models_as_typed


def fixed_text_kept(stored, formatted) -> bool:
    """FF-0404: the stored Fixed Temperature Sources text may be given back unchanged
    by an unedited table when it holds the same data as the table's formatted rows
    (only its layout differs). Text whose data the rows drop (a key no fvConstraint
    reads, such as timeStart/duration, or an entry that is not a mapping) or that is
    not YAML at all is replaced by the rows, as before."""
    import yaml
    try:
        data = yaml.safe_load(stored or '') or []
    except yaml.YAMLError:
        return False
    return data == (yaml.safe_load(formatted or '') or [])


# ----------------------------------------------------------------------------- FF-0406
# "Solve flow" / "Solve energy" (the dialog's Flow / Energy boxes under Equations) are the
# PIMPLE/SIMPLE `flow` and `thermophysics` switches of OpenFOAM 13:
#   src/finiteVolume/cfdTools/general/solutionControl/solutionControl/fluidSolutionControl/
#   fluidSolutionControl.C:48-49 (lookupOrDefault<bool>("thermophysics", true), ("flow", true)),
#   read by applications/solvers/foamRun/foamRun.C:136-184 (pimple.flow(): momentumPredictor /
#   pressureCorrector; pimple.thermophysics(): thermophysicalPredictor) and
#   foamMultiRun.C:132-227. pisoControl / simpleControl derive from fluidSolutionControl.
# They are stored in the same leaves as the Numerical Conditions page's Solve Flow / Solve
# Thermophysics combos (solutionControls/flow, solutionControls/thermophysics), which the
# fvSolution writer emits (fv_solution.py, the SOL-009 loop): one store, one writer, one
# operation (numerics.advanced.set) for the window and the API. A box is ticked unless the
# stored switch is 'no' (v13 default true). OK writes only a box that changed: unticked
# writes 'no', ticked over a stored 'no' writes 'yes'; an unchanged box writes nothing (a
# stored 'default' stays unstated). The page shows the combos only on a PIMPLE-loop case
# that is not a structural solid (conditions_rules.visibility); the boxes are editable on
# the same cases, and Energy only with the energy model on (the dialog's existing rule).
# The three energy-term boxes are not touched here (FF-0406 note: no v13 code reads them).
SOLVE = {'solve_flow': ('flow', 'Solve Flow'),
         'solve_energy': ('thermophysics', 'Solve Energy (thermophysics)')}
SOLVE_KEYS = tuple(SOLVE)


def _stored_switch(db, leaf) -> str:
    try:
        value = db.getValue(f'/numericalConditions/solutionControls/{leaf}')
    except (LookupError, ValueError, TypeError, AttributeError):
        return 'default'
    return value if value in ('yes', 'no') else 'default'


def solve_read(db) -> dict:
    return {key: _stored_switch(db, leaf) != 'no' for key, (leaf, _label) in SOLVE.items()}


def solve_editable(db) -> dict:
    from foamflow.coredb.models_db import ModelsDB
    try:
        from .conditions_rules import facts
        f = facts(db)
        shown = bool(f['pimple'] and not f['structural'])
    except Exception:                           # noqa: BLE001 - a case the facts cannot read
        shown = True
    return {'solve_flow': shown, 'solve_energy': shown and bool(ModelsDB.isEnergyModelOn())}


def solve_steps(db, values, tr=None) -> list:
    """The steps of the two switches: only a box that changed is written."""
    from xml.sax.saxutils import escape
    tr = tr or (lambda s: s)
    parent = '/numericalConditions/solutionControls'
    ns = 'xmlns="https://foamflow.org"'
    out = []
    for key, (leaf, label) in SOLVE.items():
        if key not in values or values[key] is None:
            continue
        stored = _stored_switch(db, leaf)
        if bool(values[key]) == (stored != 'no'):
            continue
        text = 'yes' if values[key] else 'no'
        path = f'{parent}/{leaf}'
        if db.exists(path):
            out.append(_steps.setValue(path, text, tr(label)))
        else:
            if not db.exists(parent):
                out.append(_steps.add('/numericalConditions', f'<solutionControls {ns}/>'))
            out.append(_steps.add(parent, f'<{leaf} {ns}>{escape(text)}</{leaf}>', tr(label)))
    return out


_read_without_solve = read
_editable_without_solve = editable
_steps_without_solve = steps


def read(db) -> dict:     # noqa: F811
    out = _read_without_solve(db)
    out.update(solve_read(db))
    return out


def editable(db=None) -> dict:     # noqa: F811
    out = _editable_without_solve(db)
    out.update(solve_editable(db))
    return out


def steps(db, values, tr=None) -> list:     # noqa: F811
    return _steps_without_solve(db, values, tr) + solve_steps(db, values, tr)


read.__wrapped__ = _read_without_solve
editable.__wrapped__ = _editable_without_solve
steps.__wrapped__ = _steps_without_solve
EDITABLE_KEYS = EDITABLE_KEYS + SOLVE_KEYS
__all__ = __all__ + ['SOLVE', 'SOLVE_KEYS', 'solve_read', 'solve_editable', 'solve_steps']


# GW.7 PF-41: in a case with several regions a Fixed Temperature Sources row names its region
def _source_refusal(text, text_refusal):
    from .fixed_temperature import text_region_refusal
    return text_refusal(text) or text_region_refusal(text)


# FF-0969 (2026-12-12): the four constraint lists act in one region each, as the Fixed Temperature Sources do
# (FF-0968). v13 builds a region's fvConstraints from system/<region>/fvConstraints only, and
# patchMeanVelocityForce.C:55-59 stops a region that has no such patch. In a case with several regions every entry
# names its region (``region:``, a region of the case, no default); a single-region case has none.
# key -> (fvModels leaf, the box's caption)
REGION_LISTS = {
    'limit_temperature_phases': ('limitTemperaturePhases', 'Per-Phase Temperature Limits (YAML)'),
    'bound_fields': ('boundFields', 'Field Bounds (YAML)'),
    'limit_mag_fields': ('limitMagFields', 'Magnitude Limits (YAML)'),
    'patch_mean_velocity_forces': ('patchMeanVelocityForces', 'Patch Mean Velocity Forces (YAML)'),
}


def entry_region_refusal(entry, index: int, regions: list):
    """``(code, message)`` when entry ``index`` (from 1) of a case with several regions names no region of the case,
    or None."""
    if not regions or not isinstance(entry, dict):
        return None
    region = str(entry.get('region') or '').strip()
    if not region:
        return 'missing', (f'entry {index}: choose the region (region: ...). The case has several regions and the '
                           f'constraint acts in one ({", ".join(regions)})')
    if region not in regions:
        return 'not_a_choice', f'entry {index}: the case has no region {region} (it has {", ".join(regions)})'
    return None


def list_region_refusal(values, names=None, tr=None, regions=None):
    """The first entry of the four lists that names no region of a case with several: ``(key, code, message)``,
    or None. Text that is not a YAML list is left to the other checks."""
    import yaml
    from .fixed_temperature import case_regions
    tr = tr or (lambda s: s)
    regions = case_regions() if regions is None else regions
    if not regions:
        return None
    for key, (_leaf, label) in REGION_LISTS.items():
        text = (values.get(key) or '').strip()
        if not text:
            continue
        try:
            entries = yaml.safe_load(text)
        except yaml.YAMLError:
            continue
        for i, entry in enumerate(entries if isinstance(entries, list) else [], 1):
            bad = entry_region_refusal(entry, i, regions)
            if bad:
                name = (names or {}).get(key) or label
                return key, bad[0], tr('{0}: {1}.').format(name, bad[1])
    return None


_fv_yaml_refusal_without_regions = fv_yaml_refusal


def fv_yaml_refusal(values, names=None, tr=None):     # noqa: F811
    return _fv_yaml_refusal_without_regions(values, names, tr) or list_region_refusal(values, names, tr)


fv_yaml_refusal.__wrapped__ = _fv_yaml_refusal_without_regions
__all__ = __all__ + ['REGION_LISTS', 'entry_region_refusal', 'list_region_refusal']
