# -*- coding: utf-8 -*-
"""Rules of the initialization section dialog
(``solution/initialization/section_dialog.py``, work package S4-3), as plain
functions the dialog and the operations (``section_ops.py``) both call.

A section lives at ``/regions/region[name]/initialization/advanced/sections/
section[name]``. The dialog creates one (the create page: a name, a type, Next)
or edits one; OK checks the values in this order, with these texts:

1. the volume fractions (when the group is ticked), the user scalars, the
   species (when the group is ticked) -- their widgets' own checks;
2. the geometry of the type (``GEOMETRY``);
3. velocity, pressure, temperature, each when ticked (``VELOCITY`` ...);
4. the additional scalar fields (``page_rules.check_additional_fields``);
5. at least one parameter configured (``nothing_text``).

The write is one batch: a new section's element (``create_step``), the type
and its geometry, the two flags, the three quantities (``head_steps``), the
volume fractions, the user scalars (``scalar_steps``), the species, the
additional scalar fields. Steps are ``commands/inputs/_steps`` dicts (and
``page_rules.call`` steps).
"""
from __future__ import annotations

import re

from ..inputs import _steps
from . import page_rules

NAME_PATTERN = r'^\w+$'
NAME_REFUSAL = 'Section name can only contain letters, numbers, and underscores'
NAME_TAKEN = 'Section with same name already exists'
NO_CELL_ZONE = 'No Cell Zone found in the region'
GEOMETRY = 'Invalid Geometry parameter'
VELOCITY = 'Invalid velocity parameter'
PRESSURE = 'Invalid pressure parameter'
TEMPERATURE = 'Invalid temperature parameter'
NOTHING = 'At least one parameter should be configured. Check one of: {}.'

#: the section types, in the order of the create page's radio buttons
TYPES = ('hex', 'cylinder', 'sphere', 'cellZone')

#: per type: the geometry leaves the edit page shows -> the labels of its boxes
GEOMETRY_LABELS = {
    'hex': {'point1': ('Min X', 'Min Y', 'Min Z'), 'point2': ('Max X', 'Max Y', 'Max Z')},
    'cylinder': {'point1': ('Axis Point1 X', 'Axis Point1 Y', 'Axis Point1 Z'),
                 'point2': ('Axis Point2 X', 'Axis Point2 Y', 'Axis Point2 Z'), 'radius': 'Cylinder Radius'},
    'sphere': {'point1': ('Center X', 'Center Y', 'Center Z'), 'radius': 'Sphere Radius'},
    'cellZone': {},
}

#: the titles of the parameter groups and boxes the refusal names
TITLES = {'velocity': 'Velocity', 'volume_fractions': 'Volume Fraction', 'pressure': 'Pressure (Pa)',
          'temperature': 'Temperature (K)'}


class Refused(ValueError):
    """A check of OK refused; ``str()`` is the dialog's text, ``field`` the
    value it is about."""

    def __init__(self, text: str, field: str = ''):
        super().__init__(text)
        self.field = field


def _db(db=None):
    if db is not None:
        return db
    from foamflow.coredb import coredb
    return coredb.CoreDB()


# --------------------------------------------------------------------------- reads
def section_xpath(rname, name) -> str:
    return page_rules.section_xpath(rname, name)


def sections_xpath(rname) -> str:
    from foamflow.coredb.initialization_db import InitializationDB
    return InitializationDB.getXPath(rname) + '/advanced/sections'


def name_refusal(text: str) -> str:
    """The Next button's name check: '' or the refusal text."""
    return '' if re.match(NAME_PATTERN, text) else NAME_REFUSAL


def name_taken(rname, name, db=None) -> bool:
    try:
        _db(db).getValue(section_xpath(rname, name) + '/type')
    except LookupError:  # Ok, No Duplication
        return False
    return True


def unique_name(rname, db=None) -> str:
    """GG-155: the first free sectionN."""
    from foamflow.coredb.initialization_db import InitializationDB
    return InitializationDB.uniqueSectionName(_db(db), rname)


def cell_zones(rname, db=None) -> list:
    """[(czid text, name)] the Cell Zone page offers (every zone but 'All')."""
    return [(str(czid), czname) for czid, czname in _db(db).getCellZones(rname) if czname != 'All']


def user_scalars(rname, db=None) -> list:
    """[(scalar id, field name)] of the region's user-defined scalars."""
    return _db(db).getUserDefinedScalarsInRegion(rname)


def fluid(rname) -> bool:
    from foamflow.coredb.material_db import MaterialDB
    from foamflow.coredb.region_db import RegionDB
    return MaterialDB.isFluid(RegionDB.getMaterial(rname))


def temperature_shown(rname) -> bool:
    """FA-A07-10: with no energy equation there is no T field (a solid region
    always shows the box)."""
    from foamflow.coredb.models_db import ModelsDB
    return not fluid(rname) or ModelsDB.isEnergyModelOn()


def read(rname, name, scalar_ids=(), db=None) -> dict:
    """What the edit page shows for a stored section: the type, its geometry
    texts, the cell zone id, the three quantities (``[enabled, text]``; the
    velocity text is ``[x, y, z]``), the flags, the volume fractions' state
    and each user scalar ``[enabled, text]``."""
    db = _db(db)
    path = section_xpath(rname, name)
    kind = db.getValue(path + '/type')
    out = {'type': kind}
    if kind not in TYPES:
        raise AssertionError
    labels = GEOMETRY_LABELS[kind]
    for leaf in ('point1', 'point2'):
        if leaf in labels:
            out[leaf] = [db.getValue(f'{path}/{leaf}/{c}') for c in 'xyz']
    if 'radius' in labels:
        out['radius'] = db.getValue(path + '/radius')
    if kind == 'cellZone':
        out['cell_zone'] = db.getValue(path + '/cellZone')
    out['velocity'] = [db.getAttribute(path + '/velocity', 'disabled') == 'false',
                       [db.getValue(f'{path}/velocity/{c}') for c in 'xyz']]
    for q in ('pressure', 'temperature'):
        out[q] = [db.getAttribute(f'{path}/{q}', 'disabled') == 'false', db.getValue(f'{path}/{q}')]
    out['volume_fractions'] = db.getAttribute(path + '/volumeFractions', 'disabled') == 'false'
    scalars = {}
    for sid in scalar_ids:
        xpath = f'{path}/userDefinedScalars/scalar[scalarID="{sid}"]/value'
        scalars[sid] = [db.getAttribute(xpath, 'disabled') == 'false', db.getValue(xpath)]
    out['scalars'] = scalars
    out['override_boundary_value'] = db.getValue(path + '/overrideBoundaryValue') == 'true'
    out['face_only_stored'] = bool(db.exists(path + '/faceOnly'))
    out['face_only'] = out['face_only_stored'] and db.getValue(path + '/faceOnly') == 'true'
    return out


# --------------------------------------------------------------------------- write steps
def create_step(rname, name, species_mid=None, species_ids=()) -> dict:
    """A new section with the given name and default values (a species
    mixture, disabled, when the region's material is a mixture)."""
    speciesXML = ''
    if species_mid is not None:
        xml = ''
        for specie in species_ids:
            xml += f'<specie><mid>{specie}</mid><value>0</value></specie>'

        speciesXML = f'''
                    <mixture disabled="true" xmlns="https://foamflow.org">
                        <mid>{species_mid}</mid>{xml}
                    </mixture>'''
    return _steps.add(sections_xpath(rname), f'''
                                <section xmlns="https://foamflow.org">
                                    <name>{name}</name>
                                    <type>hex</type>
                                    <point1><x>0</x><y>0</y><z>0</z></point1>
                                    <point2><x>0</x><y>0</y><z>0</z></point2>
                                    <radius>0</radius>
                                    <cellZone>1</cellZone>
                                    <velocity disabled="true"><x>0</x><y>0</y><z>0</z></velocity>
                                    <pressure disabled="true">0</pressure>
                                    <temperature disabled="true">300</temperature>
                                    <volumeFractions disabled="true"/>
                                    <userDefinedScalars/>
                                    <species>{speciesXML}</species>
                                    <overrideBoundaryValue>false</overrideBoundaryValue>
                                    <faceOnly>false</faceOnly>
                                </section>
                            ''')


def _floats(texts) -> list:
    return [float(t) for t in texts]


def geometry_steps(path, kind, geometry: dict, cell_zone=None) -> list:
    """The type and its geometry: ``geometry`` holds the box texts
    (``point1`` / ``point2``: [x, y, z], ``radius``); ``cell_zone`` the id of
    the zone chosen (None: none chosen, nothing written). ``kind`` None (OK
    without Next naming a type) writes nothing. Refused with ``GEOMETRY``."""
    if kind is None:
        return []
    steps = [_steps.setValue(path + '/type', kind, 'Section Type')]
    labels = GEOMETRY_LABELS[kind]
    try:  # ensure input text as decimal number
        p1 = _floats(geometry['point1']) if 'point1' in labels else None
        p2 = _floats(geometry['point2']) if 'point2' in labels else None
        r = float(geometry['radius']) if 'radius' in labels else None
    except ValueError:
        raise Refused(GEOMETRY, 'geometry') from None
    if kind == 'hex' and any(b <= a for a, b in zip(p1, p2)):
        raise Refused(GEOMETRY, 'geometry')
    if kind == 'cylinder' and (r <= 0 or p1 == p2):
        raise Refused(GEOMETRY, 'geometry')
    if kind == 'sphere' and r <= 0:   # FA-A80-8
        raise Refused(GEOMETRY, 'geometry')
    for leaf in ('point1', 'point2'):
        if leaf in labels:
            for c, text, label in zip('xyz', geometry[leaf], labels[leaf]):
                steps.append(_steps.setValue(f'{path}/{leaf}/{c}', text, label))
    if 'radius' in labels:
        steps.append(_steps.setValue(path + '/radius', geometry['radius'], labels['radius']))
    if kind == 'cellZone' and cell_zone is not None:
        steps.append(_steps.setValue(path + '/cellZone', cell_zone, 'Cell Zone'))
    return steps


def enabled_step(xpath, on) -> dict:
    return _steps.set_attribute(xpath, 'disabled', 'false' if on else 'true')


def flag_steps(path, override: bool, face_only: bool, write_face_only: bool) -> list:
    """Override Boundary Value; GG-199 (schema v65) Boundary Faces Only, written
    for a new section or one that has the leaf (an older hand-built section
    does not lose the whole save)."""
    steps = [_steps.setValue(path + '/overrideBoundaryValue', 'true' if override else 'false',
                             'Override Boundary Value')]
    if write_face_only:
        steps.append(_steps.setValue(path + '/faceOnly', 'true' if face_only else 'false', 'Boundary Faces Only'))
    return steps


def quantity_steps(path, velocity, pressure, temperature) -> tuple:
    """(steps, configured) for the three quantities; each is None (unticked)
    or its text (velocity: [x, y, z]). Refused with the quantity's text."""
    steps = []
    configured = False
    if velocity is not None:
        try:  # ensure input text as decimal number
            _floats(velocity)
        except ValueError:
            raise Refused(VELOCITY, 'velocity') from None
        steps.append(enabled_step(path + '/velocity', True))
        for c, text, label in zip('xyz', velocity, ('X-Velocity', 'Y-Velocity', 'Z-Velocity')):
            steps.append(_steps.setValue(f'{path}/velocity/{c}', text, label))
        configured = True
    else:
        steps.append(enabled_step(path + '/velocity', False))
    for q, text, refusal, label in (('pressure', pressure, PRESSURE, 'Pressure'),
                                    ('temperature', temperature, TEMPERATURE, 'Temperature')):
        if text is not None:
            try:  # ensure input text as decimal number
                float(text)
            except ValueError:
                raise Refused(refusal, q) from None
            steps.append(enabled_step(f'{path}/{q}', True))
            steps.append(_steps.setValue(f'{path}/{q}', text, label))
            configured = True
        else:
            steps.append(enabled_step(f'{path}/{q}', False))
    return steps, configured


def write_face_only(path, create: bool, db=None) -> bool:
    return create or bool(_db(db).exists(path + '/faceOnly'))


def head_steps(rname, name, create: bool, kind, geometry: dict, cell_zone, override: bool, face_only: bool,
               velocity, pressure, temperature, species_mid=None, species_ids=(), db=None) -> tuple:
    """(steps, configured): a new section's element, the type and geometry,
    the flags and the three quantities, in the dialog's order and with its
    refusals (``Refused``)."""
    path = section_xpath(rname, name)
    steps = [create_step(rname, name, species_mid, species_ids)] if create else []
    steps += geometry_steps(path, kind, geometry, cell_zone)
    steps += flag_steps(path, override, face_only, write_face_only(path, create, db))
    more, configured = quantity_steps(path, velocity, pressure, temperature)
    return steps + more, configured


def scalar_steps(path, create: bool, values: dict, names: dict) -> tuple:
    """(steps, configured) for the user scalars: ``values`` {scalar id: text or
    None (unticked)}. A new section gets a row per scalar; a stored one has
    each row enabled with its text, or disabled (an empty text too)."""
    from foamflow.coredb.initialization_db import InitializationDB
    steps = []
    configured = False
    for sid, value in values.items():
        if create:
            steps.append(_steps.add(f'{path}/userDefinedScalars',
                                    InitializationDB.buildSectionUserDefinedScalar(sid, value), names[sid]))
            configured = configured or value is not None
        else:
            xpath = f'{path}/userDefinedScalars/scalar[scalarID="{sid}"]/value'
            if value:
                steps.append(enabled_step(xpath, True))
                steps.append(_steps.setValue(xpath, value, names[sid]))
                configured = True
            else:
                steps.append(enabled_step(xpath, False))
    return steps, configured


def nothing_text(names) -> str:
    """GG-154: the refusal names the groups and boxes shown and unticked."""
    return NOTHING.format(', '.join(names))


def apply_to_writer(writer, steps) -> None:
    page_rules.apply_to_writer(writer, steps)


def new_writer():
    return page_rules.new_writer()


__all__ = ['NAME_REFUSAL', 'NAME_TAKEN', 'NO_CELL_ZONE', 'GEOMETRY', 'VELOCITY', 'PRESSURE', 'TEMPERATURE',
           'NOTHING', 'TYPES', 'TITLES', 'Refused', 'section_xpath', 'sections_xpath', 'name_refusal',
           'name_taken', 'unique_name', 'cell_zones', 'user_scalars', 'fluid', 'temperature_shown', 'read',
           'create_step', 'geometry_steps', 'enabled_step', 'flag_steps', 'quantity_steps', 'write_face_only',
           'head_steps', 'scalar_steps', 'nothing_text', 'apply_to_writer', 'new_writer']


# --------------------------------------------------------------------------- FF-0427 / FF-0369 (tail)
# Appended at the module tail: the lines above are register-cited (FF-H712).
def _finite(texts) -> bool:
    """True when every text is a finite number (a text float() refuses is
    left to the wrapped rule, which gives its own refusal)."""
    import math
    for t in texts:
        try:
            if not math.isfinite(float(t)):
                return False
        except (TypeError, ValueError):
            pass
    return True


def _geometry_steps_finite(path, kind, geometry: dict, cell_zone=None) -> list:
    """FF-0427: nan and inf parse as floats but are no coordinate or radius;
    setFields selects cells by comparing centres with the geometry
    (src/topoSetSources/cellSources/boxToCell/boxToCell.C:49,
    sphereToCell/sphereToCell.C:45-49, cylinderToCell/cylinderToCell.C:44-56),
    where a nan compares false and selects no cell without an error; they are
    refused with the dialog's geometry text."""
    if kind is not None:
        labels = GEOMETRY_LABELS[kind]
        texts = []
        for leaf in ('point1', 'point2'):
            if leaf in labels:
                texts += list(geometry[leaf])
        if 'radius' in labels:
            texts.append(geometry['radius'])
        if not _finite(texts):
            raise Refused(GEOMETRY, 'geometry')
    return _geometry_steps_finite.__wrapped__(path, kind, geometry, cell_zone)


_geometry_steps_finite.__wrapped__ = geometry_steps
geometry_steps = _geometry_steps_finite


def _quantity_steps_finite(path, velocity, pressure, temperature) -> tuple:
    """FF-0427: a nan / inf velocity, pressure or temperature is refused with
    the quantity's own text, like any other text that is not a number."""
    if velocity is not None and not _finite(velocity):
        raise Refused(VELOCITY, 'velocity')
    for q, text, refusal in (('pressure', pressure, PRESSURE), ('temperature', temperature, TEMPERATURE)):
        if text is not None and not _finite([text]):
            raise Refused(refusal, q)
    return _quantity_steps_finite.__wrapped__(path, velocity, pressure, temperature)


_quantity_steps_finite.__wrapped__ = quantity_steps
quantity_steps = _quantity_steps_finite


def _flag_steps_face_only(path, override: bool, face_only: bool, write_face_only: bool) -> list:
    """FF-0369: a section stored without the faceOnly leaf (written before
    schema v65) gets the leaf when Boundary Faces Only is ticked; unticked it
    stays absent, which reads as false. CoreDB inserts it in schema order."""
    steps = _flag_steps_face_only.__wrapped__(path, override, face_only, write_face_only)
    if not write_face_only and face_only:
        steps.append(_steps.add(path, '<faceOnly xmlns="https://foamflow.org">true</faceOnly>',
                                'Boundary Faces Only'))
    return steps


_flag_steps_face_only.__wrapped__ = flag_steps
flag_steps = _flag_steps_face_only


# FF-H1192 (2026-11-20): with no box shown and unticked the refusal read "Check one of: ." (an
# empty choice).  It then says that no parameter box is shown and what can still be entered: a
# field under Additional Fields (the dialog's Additional Fields group, which the check counts as
# configured).  Re-bound at the tail: line 38 (NOTHING) is register-cited (FF-H712).
NOTHING_NONE_SHOWN = ('At least one parameter should be configured. No parameter box is shown; '
                      'add a field under Additional Fields.')


def _nothing_text_named(names) -> str:
    """GG-154 / FF-H1192: the refusal names the groups and boxes shown and unticked; with none,
    it says so and names Additional Fields."""
    names = [str(n) for n in (names or ()) if str(n).strip()]
    return NOTHING.format(', '.join(names)) if names else NOTHING_NONE_SHOWN


_nothing_text_named.__wrapped__ = nothing_text
nothing_text = _nothing_text_named


# --------------------------------------------------------------------------- FF-0806 (tail)
# OK on the create page (no section type chosen yet) refuses with the "at least one
# parameter" text; the refusal also names the missing step (owner decision 2026-11-30).
CREATE_PAGE_NEXT = 'Choose a section type and press Next first.'


def create_page_text(names) -> str:
    """FF-0806: the create-page refusal: choose a type and press Next, then the parameters."""
    return CREATE_PAGE_NEXT + ' ' + nothing_text(names)
