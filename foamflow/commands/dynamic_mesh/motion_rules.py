# -*- coding: utf-8 -*-
"""Motion functions and moving cell zone motion definitions as functions of a
model object and a plain dict (stream S5, work package S5-1 part 2).

* :func:`apply_motion_function` -- the OK of each motion-function dialog
  (motion_functions/motion_function_dialogs.py): the same checks in the same
  order with the same sentences, then the values onto the MotionFunction;
* :func:`motion_function_values` -- a MotionFunction as the plain dict the
  dialogs show (texts as stored);
* :func:`apply_motion_definition` -- the OK of the Motion Definition dialog
  (moving_cell_zone/motion_definition_dialog.py);
* :func:`new_motion_definition`, :func:`add_motion_definition`,
  :func:`move_motion_definition`, :func:`remove_motion_definition` -- the
  page's Motion Definitions list.

A plain function dict holds ``type`` (the MotionFunctionType value) and the
keys of :data:`FUNCTION_KEYS` for that type. A vector is three texts; a
``*_rows`` value is the table its sheet dialog returns (rows of numbers).
"""
from __future__ import annotations

from .rules import DynamicMeshInputError, pfloat, tr

FUNCTION_KEYS = {
    'rotation': ('origin', 'axis', 'speed', 'time_varying_omega', 'omega_value', 'omega_rows'),
    'rotatingOscillation': ('origin', 'amplitude', 'speed'),
    'linearTranslation': ('velocity',),
    'linearOscillation': ('amplitude', 'frequency'),
    'manualPosition': ('cog', 'position_rows'),
    'sda': ('cog', 'scale_ratio', 'roll_amax', 'roll_amin', 'heave_a', 'sway_a', 'q', 'tp', 'tpn', 'd_ti',
            'd_tp'),
    'sixDoFMotion': ('cog', 'translation_file', 'translation_columns', 'rotation_file', 'rotation_columns',
                     'import_file'),
    'squareWave': ('amplitude', 'frequency', 'start', 'level'),
    'axisRotation': ('origin', 'omega'),
}
# the types the Motion Definition dialog's Add menu offers (squareWave is a point-motion velocity)
CELL_ZONE_TYPES = ('rotation', 'rotatingOscillation', 'linearTranslation', 'linearOscillation', 'manualPosition',
                   'sda', 'sixDoFMotion', 'axisRotation')
VECTORS = ('origin', 'axis', 'amplitude', 'velocity', 'cog', 'omega', 'level')
FLAGS = ('time_varying_omega',)
ROWS = {'omega_rows': 2, 'position_rows': 7}
# SDA dialog field (SDAParameters attribute) by plain key, in the dialog's order
SDA_FIELDS = {'scale_ratio': 'scaleRatio', 'roll_amax': 'rollAmax', 'roll_amin': 'rollAmin', 'heave_a': 'heaveA',
              'sway_a': 'swayA', 'q': 'Q', 'tp': 'Tp', 'tpn': 'Tpn', 'd_ti': 'dTi', 'd_tp': 'dTp'}
SIX_DOF_TEXTS = {'translation_file': 'translationFile', 'translation_columns': 'translationColumns',
                 'rotation_file': 'rotationFile', 'rotation_columns': 'rotationColumns'}


def _mf_module():
    from foamflow.base.dynamic_mesh import motion_function
    return motion_function


def function_type(value) -> str:
    types = [t.value for t in _mf_module().MotionFunctionType]
    if value not in types:
        raise DynamicMeshInputError(f'unknown motion function type {value!r}; one of {types}', field='type',
                                    reason='unknown_type')
    return value


def check_function_keys(ftype: str, values: dict, keys=None) -> None:
    keys = FUNCTION_KEYS[ftype] if keys is None else keys
    unknown = sorted(set(values) - set(keys) - {'type', 'uuid'})
    if unknown:
        raise DynamicMeshInputError(f'unknown key(s) for a {ftype} motion function: {unknown}; known: {list(keys)}',
                                    field=unknown[0], reason='unknown_key')
    for key, value in values.items():
        if key in VECTORS and not (isinstance(value, (list, tuple)) and len(value) == 3
                                   and all(isinstance(c, (str, int, float)) and not isinstance(c, bool)
                                           for c in value)):
            raise DynamicMeshInputError(f'{key}: a vector of three texts', field=key, reason='not_a_vector')
        if key in FLAGS and not isinstance(value, bool):
            raise DynamicMeshInputError(f'{key}: true or false', field=key, reason='not_a_flag')
        if key in ROWS:
            width = ROWS[key]
            if not (isinstance(value, (list, tuple)) and all(
                    isinstance(r, (list, tuple)) and len(r) == width
                    and all(isinstance(c, (int, float)) and not isinstance(c, bool) for c in r) for r in value)):
                raise DynamicMeshInputError(f'{key}: rows of {width} numbers', field=key, reason='not_rows')
        if key == 'import_file' and not isinstance(value, str):
            raise DynamicMeshInputError('import_file: a file path', field=key, reason='not_a_path')
        plain = key not in VECTORS and key not in FLAGS and key not in ROWS and key not in ('type', 'uuid')
        if plain and (isinstance(value, bool) or not isinstance(value, (str, int, float))):
            raise DynamicMeshInputError(f'{key}: a text', field=key, reason='not_a_text')


def _text(value) -> str:
    return value if isinstance(value, str) else str(value)


def vector(value, label: str, field: str):
    """VectorWidget.vector(label): each component ``PFloat(text, name=label)``."""
    from foamflow.base.xml_helper import Vector
    x, y, z = (_text(c) for c in value)
    return Vector(pfloat(x, label, field), pfloat(y, label, field), pfloat(z, label, field))


def _vector_texts(v) -> list:
    return [str(v.x), str(v.y), str(v.z)]


def motion_function_values(mf) -> dict:
    """The dialog's fields of ``mf`` as a plain dict (texts as stored; ``uuid`` keeps its identity)."""
    t = mf.functionType.value
    out = {'type': t, 'uuid': str(mf.uuid)}
    if t == 'rotation':
        om = mf.omegaFunction
        out.update(origin=_vector_texts(mf.origin), axis=_vector_texts(mf.axis), speed=str(mf.rpm),
                   time_varying_omega=om.enabled, omega_value=str(om.value),
                   omega_rows=[list(r) for r in om.values])
    elif t == 'rotatingOscillation':
        out.update(origin=_vector_texts(mf.origin), amplitude=_vector_texts(mf.angularAmplitude), speed=str(mf.rpm))
    elif t == 'linearTranslation':
        out.update(velocity=_vector_texts(mf.velocity))
    elif t == 'linearOscillation':
        out.update(amplitude=_vector_texts(mf.linearAmplitude), frequency='' if mf.frequency is None else str(mf.frequency))
    elif t == 'manualPosition':
        out.update(cog=_vector_texts(mf.origin), position_rows=mf.positions.toRows())
    elif t == 'sda':
        out['cog'] = _vector_texts(mf.origin)
        out.update({k: str(getattr(mf.sda, a)) for k, a in SDA_FIELDS.items()})
    elif t == 'sixDoFMotion':
        out['cog'] = _vector_texts(mf.origin)
        out.update({k: getattr(mf.sixDoF, a) for k, a in SIX_DOF_TEXTS.items()})
    elif t == 'squareWave':
        out.update(amplitude=_vector_texts(mf.linearAmplitude), frequency='' if mf.frequency is None else str(mf.frequency), start=str(mf.start),
                   level=_vector_texts(mf.velocity))
    elif t == 'axisRotation':
        out.update(origin=_vector_texts(mf.origin), omega=_vector_texts(mf.axisOmega))
    return out


def read_import(path: str):
    """(file name, text) of a six-DoF table picked for import (the dialog's Import...);
    a file that is not text is refused with the dialog's sentence."""
    from foamflow.openfoam.constant.six_dof_data_file import caseFileName, readDataFile
    try:
        return caseFileName(path), readDataFile(path)
    except (OSError, ValueError) as e:
        raise DynamicMeshInputError(str(e), field='import_file', reason='import_failed') from None


def imported_texts(texts: dict, file_name: str) -> dict:
    """SixDoFMotionDialog.importDataFile on the four texts: the translation file names the
    imported copy; an empty, same-file or same-copy rotation file follows it."""
    from foamflow.openfoam.constant.six_dof_data_file import caseFileReference, referencedConstantName
    texts = dict(texts)
    previous = texts['translation_file'].strip()
    texts['translation_file'] = caseFileReference(file_name)
    rotation = texts['rotation_file'].strip()
    if not rotation or rotation == previous or referencedConstantName(rotation) == file_name:
        texts['rotation_file'] = caseFileReference(file_name)
    return texts


def apply_motion_function(mf, values: dict, imported=None, keep_import: bool = True):
    """The OK of the motion-function dialog of ``mf.functionType`` with ``values`` (keys
    not given keep what ``mf`` holds). ``imported`` is the (file name, text) of a six-DoF
    table import made in the dialog; it is kept with the project once the values pass."""
    t = mf.functionType.value
    check_function_keys(t, values)
    v = {**motion_function_values(mf), **values}
    mf_module = _mf_module()

    if t == 'rotation':
        c = 'RotationDialog'
        origin = vector(v['origin'], tr(c, 'Origin'), 'origin')
        axis = vector(v['axis'], tr(c, 'Axis'), 'axis')
        rpm = pfloat(_text(v['speed']), tr(c, 'Speed'), 'speed')
        timeVarying = bool(v['time_varying_omega'])
        omegaValue = pfloat(_text(v['omega_value']), tr(c, 'Angular Value'), 'omega_value') if timeVarying else None
        rows = [list(r) for r in v['omega_rows']]
        if timeVarying and not rows:
            raise DynamicMeshInputError(tr(c, 'Enter at least one scale-table row.'), field='omega_rows',
                                        reason='no_rows')
        mf.origin = origin
        mf.axis = axis
        mf.rpm = rpm
        mf.omegaFunction = (mf_module.OmegaFunction(functionType='scaleTable', values=rows, value=omegaValue)
                            if timeVarying else mf_module.OmegaFunction())
    elif t == 'rotatingOscillation':
        c = 'RotatingOscillationDialog'
        origin = vector(v['origin'], tr(c, 'Origin'), 'origin')
        amplitude = vector(v['amplitude'], tr(c, 'Amplitude'), 'amplitude')
        rpm = pfloat(_text(v['speed']), tr(c, 'Speed'), 'speed')
        mf.origin = origin
        mf.angularAmplitude = amplitude
        mf.rpm = rpm
    elif t == 'linearTranslation':
        mf.velocity = vector(v['velocity'], 'Velocity', 'velocity')
    elif t == 'linearOscillation':
        amplitude = vector(v['amplitude'], 'Amplitude', 'amplitude')
        frequency = _frequency(t, v['frequency'], tr('LinearOscillationDialog', 'Frequency'))
        mf.linearAmplitude = amplitude
        mf.frequency = frequency
    elif t == 'manualPosition':
        origin = vector(v['cog'], 'Center of Gravity', 'cog')
        mf.origin = origin
        mf.positions = mf_module.Positions.fromRows([list(r) for r in v['position_rows']])
    elif t == 'sda':
        c = 'SDADialog'
        numbers = {}
        for key, attr in SDA_FIELDS.items():
            try:
                numbers[attr] = float(_text(v[key]))
            except ValueError:
                raise DynamicMeshInputError(tr(c, f'Invalid value for {attr}.'), field=key,
                                            reason='not_a_number') from None
        # MOTION-D8a: SDA::transformation (SDA.C:72-84) divides by dTi, by r = dTp/dTi and by 2*Q
        # DMPHYS phase 3: each refusal names the OpenFOAM 13 reason (solver_limits.SDA_REASONS)
        from .solver_limits import SDA_REASONS
        problem = (('tp', tr(c, SDA_REASONS['tp'])) if numbers['Tp'] <= 0
                   else ('d_ti', tr(c, SDA_REASONS['d_ti'])) if numbers['dTi'] == 0
                   else ('d_tp', tr(c, SDA_REASONS['d_tp'])) if numbers['dTp'] == 0
                   else ('q', tr(c, SDA_REASONS['q'])) if numbers['Q'] <= 0 else None)
        if problem:
            raise DynamicMeshInputError(problem[1], field=problem[0], reason='out_of_range')
        mf.origin = vector(v['cog'], tr(c, 'Center of Gravity'), 'cog')
        for attr, number in numbers.items():
            setattr(mf.sda, attr, number)
    elif t == 'sixDoFMotion':
        c = 'SixDoFMotionDialog'
        texts = {k: _text(v[k]) for k in SIX_DOF_TEXTS}
        if imported is not None:
            texts = imported_texts(texts, imported[0])
        origin = vector(v['cog'], tr(c, 'Center of Gravity'), 'cog')
        problem = six_dof_table_problem(mf, texts, imported)       # MOTION-D8b
        if problem:
            raise DynamicMeshInputError(problem[1], field=problem[0], reason='table_refused')
        mf.origin = origin
        for key, attr in SIX_DOF_TEXTS.items():
            setattr(mf.sixDoF, attr, texts[key].strip())
        if imported is not None and keep_import:
            from foamflow.openfoam.constant.six_dof_data_file import storeImportedDataFile
            storeImportedDataFile(mf, imported[0], imported[1])
    elif t == 'squareWave':
        c = 'SquareWaveDialog'
        amplitude = vector(v['amplitude'], tr(c, 'Amplitude'), 'amplitude')
        frequency = _frequency(t, v['frequency'], tr(c, 'Frequency'))
        start = pfloat(_text(v['start']), tr(c, 'Start'), 'start')
        level = vector(v['level'], tr(c, 'Level'), 'level')
        mf.linearAmplitude = amplitude
        mf.frequency = frequency
        mf.start = start
        mf.velocity = level
    elif t == 'axisRotation':
        c = 'AxisRotationDialog'
        origin = vector(v['origin'], tr(c, 'Origin'), 'origin')
        omega = vector(v['omega'], tr(c, 'Angular Velocity'), 'omega')
        if not any(float(x) for x in omega.toFloatList()):
            # MOTION-D8c: the axis is theta/mag(theta), theta = t*omega (axisRotationMotion.C:76-78)
            raise DynamicMeshInputError(tr(c, 'Angular Velocity must not be zero: its direction is the axis.'),
                                        field='omega', reason='zero')
        mf.origin = origin
        mf.axisOmega = omega
    return mf


def _frequency(ftype, text, label):
    """DMPHYS phase 3 (owner 2026-11-19): OpenFOAM 13 requires the frequency (oscillatingLinearMotion.C:93,
    Square.C:40) and bounds it nowhere: blank is refused with that reason; 0 and a negative
    frequency run, accepted with a warning naming the consequence (solver_limits.frequency_warnings)."""
    from .solver_limits import frequency_refusal, frequency_warnings, warn
    if refusal := frequency_refusal(ftype, text, label):
        raise DynamicMeshInputError(refusal, field='frequency', reason='required')
    frequency = pfloat(_text(text), label, 'frequency')
    for sentence in frequency_warnings(ftype, frequency, label):
        warn('frequency', sentence)
    return frequency


def six_dof_table_problem(mf, texts: dict, imported=None):
    """SixDoFMotionDialog._tableProblem: (field, sentence) or None."""
    from foamflow.openfoam.constant import six_dof_data_file
    from foamflow.openfoam.file_system import FileSystem
    if imported is not None:
        importedName = imported[0]
    else:
        record = six_dof_data_file.importedDataFile(mf)
        importedName = record['fileName'] if record else None
    constantPath = FileSystem.caseRoot() / 'constant' if FileSystem.hasCase() else None
    c = 'SixDoFMotionDialog'
    for label, prefix in ((tr(c, 'Translation'), 'translation'), (tr(c, 'Rotation'), 'rotation')):
        problem = six_dof_data_file.tableEntryProblem(
            label, texts[f'{prefix}_file'], texts[f'{prefix}_columns'], importedName, constantPath)
        if problem:
            return f'{prefix}_file', problem
    return None


def new_motion_function(ftype: str, order: int, uuid=None):
    """MotionFunction(uuid=uuid4(), order, functionType) as the Add menu makes it."""
    from uuid import UUID, uuid4
    mf_module = _mf_module()
    try:
        uuid = UUID(uuid) if uuid else uuid4()
    except ValueError:
        raise DynamicMeshInputError(f'uuid: not a uuid {uuid!r}', field='uuid', reason='not_a_uuid') from None
    return mf_module.MotionFunction(uuid=uuid, order=order,
                                    functionType=mf_module.MotionFunctionType(function_type(ftype)))


# ---------------------------------------------------------------------------
# Motion definitions (moving cell zone)

def check_definition_keys(values: dict) -> None:
    keys = ('name', 'cell_zones', 'functions')
    unknown = sorted(set(values) - set(keys))
    if unknown:
        raise DynamicMeshInputError(f'unknown key(s) of a motion definition: {unknown}; known: {list(keys)}',
                                    field=unknown[0], reason='unknown_key')
    if 'name' in values and not isinstance(values['name'], str):
        raise DynamicMeshInputError('name: a text', field='name', reason='not_a_text')
    if 'cell_zones' in values and not (isinstance(values['cell_zones'], list)
                                       and all(isinstance(z, str) for z in values['cell_zones'])):
        raise DynamicMeshInputError('cell_zones: a list of cell zone ids', field='cell_zones', reason='not_a_list')
    if 'functions' in values and not (isinstance(values['functions'], list)
                                      and all(isinstance(f, dict) for f in values['functions'])):
        raise DynamicMeshInputError('functions: a list of motion function dicts', field='functions',
                                    reason='not_a_list')


def selectable_cell_zones() -> dict:
    """{cell zone id: shown name} the Select button offers (CellZoneDB.getCellZoneOnlySelectorItems)."""
    from foamflow.coredb.cell_zone_db import CellZoneDB
    return {item.data: item.text for item in CellZoneDB.getCellZoneOnlySelectorItems()}


def check_cell_zones(ids) -> list:
    offered = selectable_cell_zones()
    unknown = [z for z in ids if z not in offered]
    if unknown:
        raise DynamicMeshInputError(f'cell zone id(s) the Select button does not offer: {unknown}; offered: '
                                    f'{sorted(offered)}', field='cell_zones', reason='unknown_cell_zone')
    return list(ids)


def apply_motion_definition(md, name: str, cell_zones, functions, existing_names):
    """MotionDefinitionDialog._accept: the name must be free, at least one function;
    then the functions are renumbered and name, cell zones and functions set."""
    c = 'MotionDefinitionDialog'
    if name in existing_names:
        raise DynamicMeshInputError(tr(c, 'The name "{0}" is already in use.').format(name), field='name',
                                    reason='name_in_use', name=name)
    if not functions:
        raise DynamicMeshInputError(tr(c, 'At least one motion function must be defined.'), field='functions',
                                    reason='no_function')
    for i, mf in enumerate(functions):
        mf.order = i + 1
    md.name = name
    md.cellZones = list(cell_zones)
    md.motionFunctions = functions
    return md


def next_motion_name(motion) -> str:
    """DynamicMeshPage._addMotionDefinition: Motion-<n>, n from the list length + 1 up to a free name."""
    existing = {md.name for md in motion.motionDefinitions}
    n = len(motion.motionDefinitions) + 1
    while f'Motion-{n}' in existing:
        n += 1
    return f'Motion-{n}'


def new_motion_definition(motion):
    """The definition the page's Add opens the dialog with."""
    from foamflow.base.dynamic_mesh.motion_definition import MotionDefinition
    return MotionDefinition(name=next_motion_name(motion), order=len(motion.motionDefinitions) + 1)


def add_motion_definition(motion, md):
    motion.motionDefinitions.append(md)


def move_motion_definition(motion, fromRow: int, toRow: int):
    """Move Up / Move Down: swap, then renumber (FA-A33-3: load sorts by order)."""
    mds = motion.motionDefinitions
    mds[fromRow], mds[toRow] = mds[toRow], mds[fromRow]
    for i, md in enumerate(mds, 1):
        md.order = i


def remove_motion_definition(motion, row: int):
    del motion.motionDefinitions[row]


def motion_definition_values(md) -> dict:
    return {'name': md.name, 'order': md.order, 'cell_zones': list(md.cellZones),
            'functions': [motion_function_values(mf) for mf in md.motionFunctions]}


def build_functions(dicts, current=(), keep_import: bool = True):
    """MotionFunctions for the plain dicts, as the Motion Definition dialog holds them at OK:
    a dict whose ``uuid`` names a function of ``current`` edits a copy of it, any other is
    new (Add menu). The first refused function refuses all, with its dialog's sentence.
    ``keep_import=False`` checks a six-DoF import without keeping it (a dry run)."""
    import copy
    known = {str(mf.uuid): mf for mf in current}
    given = [d.get('uuid') for d in dicts if d.get('uuid') is not None]
    if len(given) != len(set(given)):
        raise DynamicMeshInputError('functions: a uuid appears twice', field='uuid', reason='duplicate_uuid')
    out = []
    for i, values in enumerate(dicts):
        values = dict(values)
        uuid = values.pop('uuid', None)
        if uuid is not None and not isinstance(uuid, str):
            raise DynamicMeshInputError('uuid: a text', field='uuid', reason='not_a_text')
        if uuid in known:
            mf = copy.deepcopy(known[uuid])
            if 'type' in values and values['type'] != mf.functionType.value:
                raise DynamicMeshInputError(f'functions[{i}]: the type of an existing function does not change',
                                            field='type', reason='type_fixed')
        else:       # new (Add menu); a given uuid is kept (the dialog's own function, e.g. its import)
            mf = new_motion_function(values.get('type'), i + 1, uuid)
        imported = read_import(values.pop('import_file')) if 'import_file' in values else None
        values.pop('type', None)
        out.append((mf, values, imported))
    # the checks run first; a six-DoF import is kept only when every function passes
    staged = []
    for mf, values, imported in out:
        apply_motion_function(copy.deepcopy(mf), values, imported, keep_import=False)
        staged.append((mf, values, imported))
    return [apply_motion_function(mf, values, imported, keep_import) for mf, values, imported in staged]


# D-DM3 item 2: a six-DoF table the Six-DoF Motion dialog picked and holds with the function until
# the page's Save (held_imports) is named in the function's plain dict as 'import_file', as the
# dialog's own dict named it before its OK; the motion definition / point motion commands read it.
_motion_function_values_unheld = motion_function_values


def motion_function_values(mf) -> dict:
    from .held_imports import held_path
    values = _motion_function_values_unheld(mf)
    path = held_path(mf)
    if path:
        values['import_file'] = path
    return values
