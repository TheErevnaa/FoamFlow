# -*- coding: utf-8 -*-
"""Table ``velocityInlet`` of ``boundary.fields`` (velocity_inlet_dialog.py, and
mapped_dialog.py, which is the same dialog for a ``mapped`` boundary): the
inlet velocity.

* ``specification`` -- ``component`` or ``magnitudeNormal``;
  ``coordinate_system`` -- ``cartesian`` or ``localCylindrical`` (written in
  both specifications, as the dialog writes it);
* ``profile`` -- the profiles the dialog offers for the specification and
  coordinate system (``offered_profiles``): constant and temporal everywhere;
  spatial, turbulent inlet, mapped internal, external mapped and coded for a
  Cartesian component only; interstitial only where the writer takes it
  (multiphaseEuler or the dense-particle carrier); the three sample-patch
  profiles only for a ``mapped`` boundary whose mesh patch is ``mapped``. On
  multiphaseEuler only a Cartesian component with constant, mapped internal,
  mapped value or interstitial;
* the values each profile reads: ``constant_x/y/z`` (the Cartesian vector,
  also the reference / average / seed of the turbulent, mapped and
  interstitial profiles), ``magnitude``, ``fluctuation_x/y/z``,
  ``mapped_interpolation_scheme`` (empty: ``cell``), ``mapped_offset_x/y/z``,
  ``mapped_set_average``, ``axial_velocity``, ``radial_velocity``,
  ``angular_speed``, ``axis_origin_x/y/z``, ``axis_direction_x/y/z``;
* the tables (rows of a newly edited table; null keeps the stored one):
  ``spatial_distribution`` [x, y, z, Ux, Uy, Uz], ``component_temporal``
  [t, Ux, Uy, Uz], ``magnitude_temporal`` [t, Umag], ``cylindrical_temporal``
  [t, u, v, omega]; the stored rows are read-only fields.

The coded profile's four leaves are group ``coded_velocity``
(coded_velocity.py); its turbulence, temperature, scalars, species, volume
fractions, pressure treatment and per-phase velocities are
``boundary.turbulence``, group ``temperature``, ``inputs.scalars``,
``inputs.species``, ``inputs.volume_fractions``, groups ``inlet_pressure``
and ``phase_inlets``.

The dialog's number checks keep its order and texts (``velocity_values``,
PFloat's "<label> - <reason>"). ``steps`` is ``InletVelocity.applyToDB``.
The window saves the velocity, the temperature, scalars and species (its
``data()`` path), its batch writer and the configuration count in one
transaction (``BoundaryService.updateBoundaryCondition``), then the pressure
treatment and the per-phase velocities in a second one.
"""
from __future__ import annotations

from typing import Optional

from . import _bsteps, coded_velocity
from .fields import Field, Table

NS = 'https://foamflow.org'
COMPONENT, MAGNITUDE = 'component', 'magnitudeNormal'
CARTESIAN, CYLINDRICAL = 'cartesian', 'localCylindrical'
CONSTANT, SPATIAL, TEMPORAL = 'constant', 'spatialDistribution', 'temporalDistribution'
TURBULENT, MAPPED_INTERNAL, EXTERNAL, CODED = 'turbulentInlet', 'mappedInternalValue', 'externalMapped', 'coded'
INTERSTITIAL = 'interstitialInletVelocity'
MAPPED_VALUE, MAPPED_FLOW_RATE, MAPPED_FLUX = 'mappedValue', 'mappedFlowRateVelocity', 'mappedVelocityFlux'
PROFILES = (CONSTANT, SPATIAL, TEMPORAL, TURBULENT, MAPPED_INTERNAL, EXTERNAL, CODED, INTERSTITIAL, MAPPED_VALUE,
            MAPPED_FLOW_RATE, MAPPED_FLUX)
CARTESIAN_ONLY = (SPATIAL, TURBULENT, MAPPED_INTERNAL, EXTERNAL, CODED)
MAPPED_PATCH_ONLY = (MAPPED_VALUE, MAPPED_FLOW_RATE, MAPPED_FLUX)
EULER_PROFILES = (CONSTANT, MAPPED_INTERNAL, MAPPED_VALUE, INTERSTITIAL)
# the profiles that show and write the Cartesian constant vector
VECTOR_PROFILES = (CONSTANT, TURBULENT, MAPPED_INTERNAL, MAPPED_VALUE, MAPPED_FLOW_RATE, MAPPED_FLUX, INTERSTITIAL)

LABELS = {'constant_x': 'X-Velocity', 'constant_y': 'Y-Velocity', 'constant_z': 'Z-Velocity',
          'magnitude': 'Velocity Magnitude', 'fluctuation_x': 'Fluctuation X', 'fluctuation_y': 'Fluctuation Y',
          'fluctuation_z': 'Fluctuation Z', 'mapped_offset': 'Sampling Offset', 'axis_origin': 'Axis Origin',
          'axis_direction': 'Axis Direction', 'axial_velocity': 'Axial Velocity',
          'radial_velocity': 'Radiant Velocity', 'angular_speed': 'Angular Speed'}
# table field -> (store path under velocity, columns)
TABLES_OF = {'spatial_distribution': ('component/spatialDistribution', ('x', 'y', 'z', 'vx', 'vy', 'vz')),
             'component_temporal': ('component/temporalDistribution/piecewiseLinear', ('t', 'x', 'y', 'z')),
             'magnitude_temporal': ('magnitudeNormal/temporalDistribution/piecewiseLinear', ('t', 'v')),
             'cylindrical_temporal': ('localCylindrical/temporalDistribution', ('t', 'u', 'v', 'omega'))}
_XYZ = 'xyz'


def _pfloat(text, label):
    from ._params import pfloat as PFloat       # FF-0285: the one $name resolver
    return str(PFloat('' if text is None else str(text), label))


def velocity_values(values: dict, labels: Optional[dict] = None) -> dict:
    """The velocity texts to store (stripped), checked as the dialog checks
    them, in its order; ValueError with PFloat's text. ``values`` holds the
    choices and the texts by field name."""
    labels = {**LABELS, **(labels or {})}
    spec, coord, profile = values['specification'], values['coordinate_system'], values['profile']
    out = {'specification': spec, 'coordinate_system': coord, 'profile': profile}

    def num(*names, label=None):
        for n in names:
            out[n] = _pfloat(values.get(n), label or labels[n])

    if spec == MAGNITUDE:
        if profile == CONSTANT:
            num('magnitude')
    elif coord == CARTESIAN:
        if profile in VECTOR_PROFILES:
            num('constant_x', 'constant_y', 'constant_z')
        if profile == TURBULENT:
            num('fluctuation_x', 'fluctuation_y', 'fluctuation_z')
        elif profile == MAPPED_INTERNAL:
            out['mapped_interpolation_scheme'] = str(values.get('mapped_interpolation_scheme') or '').strip() or 'cell'
            num(*(f'mapped_offset_{a}' for a in _XYZ), label=labels['mapped_offset'])
        elif profile == MAPPED_VALUE:
            out['mapped_set_average'] = bool(values.get('mapped_set_average'))
    else:
        num(*(f'axis_origin_{a}' for a in _XYZ), label=labels['axis_origin'])
        num(*(f'axis_direction_{a}' for a in _XYZ), label=labels['axis_direction'])
        if profile == CONSTANT:
            num('axial_velocity', 'radial_velocity', 'angular_speed')
    return out


def _cell(v, raw) -> str:
    text = str(v)
    return text[:-2] if not raw and isinstance(v, float) and text.endswith('.0') else text


def table_xml(tag: str, columns, rows, raw: bool = True) -> str:
    """``SimpleSheetData.toElement``: one element per column, the rows' cells
    joined by spaces (``raw``: ``str`` of each cell, as the window's tables;
    else a whole float without its ``.0``, the command's numbers)."""
    from xml.sax.saxutils import escape
    cols = ''.join(f'<{c}>{escape(" ".join(_cell(r[i], raw) for r in rows))}</{c}>' for i, c in enumerate(columns))
    return f'<{tag} xmlns="{NS}">{cols}</{tag}>'


def _vector_xml(tag, values, prefix) -> str:
    from xml.sax.saxutils import escape
    return (f'<{tag} xmlns="{NS}">' + ''.join(f'<{a}>{escape(values[f"{prefix}_{a}"])}</{a}>' for a in _XYZ)
            + f'</{tag}>')


def _leaf_xml(tag, text) -> str:
    from xml.sax.saxutils import escape
    return f'<{tag} xmlns="{NS}">{escape(text)}</{tag}>'


def steps(db, bxpath: str, values: dict, tables: Optional[dict] = None, raw: bool = True,
          coded: Optional[dict] = None) -> list:
    """``InletVelocity.applyToDB``: the specification and coordinate system,
    then the profile and what it reads. ``values``: ``velocity_values``'
    result; ``tables``: {table field: rows or None (keeps the stored one)};
    ``coded``: the coded group's values (the window saves them here; the
    command through group ``coded_velocity``). Optional leaves a project saved
    before they existed lacks are added."""
    tables = tables or {}
    v = bxpath + '/velocityInlet/velocity'
    c = v + '/component'
    spec, coord, profile = values['specification'], values['coordinate_system'], values['profile']
    out = [_bsteps.setNoted(v + '/specification', spec, 'specification', None),
           _bsteps.setNoted(v + '/coordinateSystem', coord, 'coordinate_system', None)]

    def table(name, tag=None):
        rows = tables.get(name)
        if rows is not None:
            rel, columns = TABLES_OF[name]
            out.append(_bsteps.replace(f'{v}/{rel}', table_xml(tag or rel.rsplit('/', 1)[1], columns, rows, raw),
                                       name, bare=True))

    def optional(tag, xml, name):
        if db.exists(f'{c}/{tag}'):
            out.append(_bsteps.replace(f'{c}/{tag}', xml, name, bare=True))
        else:
            out.append(_bsteps.add(c, xml, name))

    def constant():
        out.append(_bsteps.replace(c + '/constant', _vector_xml('constant', values, 'constant'), 'constant',
                                   bare=True))

    if spec == MAGNITUDE:
        out.append(_bsteps.setNoted(v + '/magnitudeNormal/profile', profile, 'profile', None))
        if profile == CONSTANT:
            out.append(_bsteps.setNoted(v + '/magnitudeNormal/constant', values['magnitude'], 'magnitude', None))
        elif profile == TEMPORAL:
            table('magnitude_temporal')
    elif coord == CARTESIAN:
        out.append(_bsteps.setNoted(c + '/profile', profile, 'profile', None))
        if profile in (CONSTANT, INTERSTITIAL, MAPPED_FLOW_RATE, MAPPED_FLUX):
            constant()
        elif profile == SPATIAL:
            table('spatial_distribution')
        elif profile == TEMPORAL:
            table('component_temporal')
        elif profile == TURBULENT:
            constant()
            optional('fluctuationScale', _vector_xml('fluctuationScale', values, 'fluctuation'), 'fluctuation_x')
        elif profile == MAPPED_INTERNAL:
            constant()
            if db.exists(c + '/mappedInterpolationScheme'):
                out.append(_bsteps.setNoted(c + '/mappedInterpolationScheme', values['mapped_interpolation_scheme'],
                                            'mapped_interpolation_scheme', None))
            else:
                out.append(_bsteps.add(c, _leaf_xml('mappedInterpolationScheme',
                                                    values['mapped_interpolation_scheme']),
                                       'mapped_interpolation_scheme'))
            optional('mappedOffset', _vector_xml('mappedOffset', values, 'mapped_offset'), 'mapped_offset_x')
        elif profile == MAPPED_VALUE:
            constant()
            flag = 'true' if values.get('mapped_set_average') else 'false'
            if db.exists(c + '/mappedSetAverage'):
                out.append(_bsteps.setNoted(c + '/mappedSetAverage', flag, 'mapped_set_average', None))
            else:
                out.append(_bsteps.add(c, _leaf_xml('mappedSetAverage', flag), 'mapped_set_average'))
        elif profile == CODED and coded is not None:
            out += coded_velocity.steps(bxpath, coded)[3:]
    else:
        lc = v + '/localCylindrical'
        out.append(_bsteps.setNoted(lc + '/profile', profile, 'profile', None))
        if profile == CONSTANT:
            for name, tag in (('axial_velocity', 'axialVelocity'), ('radial_velocity', 'radialVelocity'),
                              ('angular_speed', 'angularSpeed')):
                out.append(_bsteps.setNoted(f'{lc}/constant/{tag}', values[name], name, None))
        elif profile == TEMPORAL:
            table('cylindrical_temporal')
        out += [_bsteps.replace(lc + '/axisOrigin', _vector_xml('axisOrigin', values, 'axis_origin'), 'axis_origin_x',
                                bare=True),
                _bsteps.replace(lc + '/axisDirection', _vector_xml('axisDirection', values, 'axis_direction'),
                                'axis_direction_x', bare=True)]
    return out


# ------------------------------------------------- the window's data() path of its other groups
def scalars_steps(bxpath: str, rows) -> list:
    """``updateUserDefinedScalarsInDB``: the scalars element emptied and
    refilled with ``rows`` [(scalar id, text)]; None: untouched."""
    if rows is None:
        return []
    body = ''.join(f'<scalar><scalarID>{_esc(i)}</scalarID><value>{_esc(t)}</value></scalar>' for i, t in rows)
    return [_bsteps.place(bxpath + '/userDefinedScalars', f'<userDefinedScalars xmlns="{NS}">{body}'
                                                          f'</userDefinedScalars>', 'userDefinedScalars')]


def species_steps(db, bxpath: str, mid, ratios) -> list:
    """``updateSpeciesInDB``: each specie's value text of mixture ``mid``
    (``ratios`` [(specie mid, text)]; None: untouched); the value element
    keeps any attribute it carries, as setting its text does."""
    if ratios is None:
        return []
    from xml.sax.saxutils import quoteattr
    m = f'{bxpath}/species/mixture[mid="{mid}"]'
    out = []
    for s, t in ratios:
        path = f'{m}/specie[mid="{s}"]/value'
        attrs = ''.join(f' {k}={quoteattr(v)}' for k, v in db.getElement(path).attrib.items())
        out.append(_bsteps.place(path, f'<value xmlns="{NS}"{attrs}>{_esc(t)}</value>', 'species'))
    return out


def _esc(text) -> str:
    from xml.sax.saxutils import escape
    return escape(str(text))


# ----------------------------------------------------------------- what the case offers
def interstitial_applies(db=None) -> bool:
    try:
        from foamflow.coredb.models_db import ModelsDB
        if ModelsDB.anyEulerEulerRegion(db):
            return True
        from foamflow.openfoam.v13.euler_bc_policy import is_dense_particle_carrier
        return is_dense_particle_carrier()
    except Exception:                                # noqa: BLE001 - as the dialog: not offered
        return False


def is_euler(db=None) -> bool:
    from foamflow.coredb.models_db import ModelsDB
    return ModelsDB.anyEulerEulerRegion(db)


def mapped_value_applies(bcid) -> bool:
    """A ``mapped`` mesh patch (mappedValueFvPatchField.C:150-160)."""
    from foamflow.openfoam.polymesh.mapped_patch import mappingFromMesh
    from . import mapped
    return mappingFromMesh(mapped.mesh_entry(bcid))['meshType'] == 'mapped'


def offered_profiles(spec, coord, case: dict) -> tuple:
    """The profiles the dialog offers; ``case``: {'euler', 'interstitial',
    'mapped_value'}."""
    cart = spec == COMPONENT and coord == CARTESIAN
    out = [p for p in PROFILES if (cart or p not in CARTESIAN_ONLY)
           and (p != INTERSTITIAL or (cart and case.get('interstitial')))
           and (p not in MAPPED_PATCH_ONLY or (cart and case.get('mapped_value')))]
    if case.get('euler'):
        out = [p for p in out if p in EULER_PROFILES]
    return tuple(out)


def case_of(db, ctx) -> dict:
    return {'euler': is_euler(db), 'interstitial': interstitial_applies(db),
            'mapped_value': ctx['type'] == 'mapped' and mapped_value_applies(ctx['bcid'])}


# ----------------------------------------------------------------- the table
def _read(db, ctx):
    v = ctx['xpath'] + '/velocityInlet/velocity'
    c, lc = v + '/component', v + '/localCylindrical'

    def get(path, default=None):
        return db.getValue(path) if db.exists(path) else default
    spec, coord = db.getValue(v + '/specification'), db.getValue(v + '/coordinateSystem')
    profile = (get(v + '/magnitudeNormal/profile') if spec == MAGNITUDE
               else get(c + '/profile') if coord == CARTESIAN else get(lc + '/profile'))
    out = {'specification': spec, 'coordinate_system': coord, 'profile': profile,
           'magnitude': get(v + '/magnitudeNormal/constant'),
           'mapped_interpolation_scheme': get(c + '/mappedInterpolationScheme', 'cell'),
           'mapped_set_average': get(c + '/mappedSetAverage') == 'true',
           'axial_velocity': get(lc + '/constant/axialVelocity'),
           'radial_velocity': get(lc + '/constant/radialVelocity'),
           'angular_speed': get(lc + '/constant/angularSpeed')}
    for a in _XYZ:
        out[f'constant_{a}'] = get(f'{c}/constant/{a}')
        out[f'fluctuation_{a}'] = get(f'{c}/fluctuationScale/{a}', '0')
        out[f'mapped_offset_{a}'] = get(f'{c}/mappedOffset/{a}', '0')
        out[f'axis_origin_{a}'] = get(f'{lc}/axisOrigin/{a}')
        out[f'axis_direction_{a}'] = get(f'{lc}/axisDirection/{a}')
    for name, (rel, columns) in TABLES_OF.items():
        out[name] = None
        el = f'{v}/{rel}'
        out[name + '_stored'] = ([[float(x) for x in row] for row in zip(*(
            (db.getValue(f'{el}/{col}') or '').split() for col in columns))] if db.exists(el) else None)
    return out


def _check(values, env=None):
    case = case_of(env['db'], env['ctx']) if env else {}
    spec, coord, profile = values.get('specification'), values.get('coordinate_system'), values.get('profile')
    if case.get('euler') and (spec != COMPONENT or coord != CARTESIAN):
        field = 'specification' if spec != COMPONENT else 'coordinate_system'
        return field, 'not_applicable', 'multiphaseEuler takes a Cartesian component velocity (one per phase)'
    offered = offered_profiles(spec, coord, case)
    if profile not in offered:
        return 'profile', 'not_applicable', profile_refusal(profile, spec, coord, case) or f'profile {profile!r} is not offered here; offered: {list(offered)}'  # noqa: E501 FF-0777
    try:
        velocity_values(values)
    except ValueError as e:
        return _field_of(str(e)), 'not_a_number', str(e)
    if spec == COMPONENT and coord == CARTESIAN and profile == CODED and env:
        stored = coded_velocity.read(env['db'], env['ctx'])
        refused = coded_velocity.check(stored)
        if refused:
            return 'profile', refused[1], refused[2]
    return None


def _field_of(msg) -> str:
    for name, label in sorted(LABELS.items(), key=lambda kv: -len(kv[1])):
        if msg.startswith(label):
            return name if name not in ('mapped_offset', 'axis_origin', 'axis_direction') else f'{name}_x'
    return 'profile'


def _write(db, ctx, values, labels, env):
    tables = {name: values.get(name) for name in TABLES_OF}
    return steps(db, ctx['xpath'], velocity_values(values), tables, raw=False)


def _choices(db, ctx):
    case = case_of(db, ctx)
    specs = [COMPONENT] if case['euler'] else [COMPONENT, MAGNITUDE]
    coords = [CARTESIAN] if case['euler'] else [CARTESIAN, CYLINDRICAL]
    profiles = _OfferedProfiles(sorted({p for s in specs for c in coords for p in offered_profiles(s, c, case)},
                      key=PROFILES.index), case)  # FF-0777: the choices say why one is not offered
    return {'specification': specs, 'coordinate_system': coords, 'profile': profiles}


def _when(spec=None, coord=None, profiles=None):
    def when(values, env=None):
        if spec is not None and values.get('specification') != spec:
            return False
        if coord is not None and values.get('coordinate_system') != coord:
            return False
        return profiles is None or values.get('profile') in profiles
    return when


def _cart(*profiles):
    return _when(COMPONENT, CARTESIAN, profiles)


def _cyl(profiles=None):
    def when(values, env=None):
        return values.get('specification') != MAGNITUDE and values.get('coordinate_system') == CYLINDRICAL and (
            profiles is None or values.get('profile') in profiles)
    return when


def _tables():
    def num(name, label, when, text, desc='a number or a $ parameter'):
        return Field(name, '', 'number', label, leaf=False, when=when, when_text=text, description=desc)

    def tab(name, label, when, text, cols):
        return (Field(name, '', 'table', label, leaf=False, when=when, when_text=text,
                      description=f'rows {cols} of a newly edited table (null keeps the stored one)'),
                Field(name + '_stored', '', 'table', label + ' (stored)', leaf=False, read_only=True))
    cart_text = 'specification is component, coordinate_system is cartesian'
    cyl_text = 'specification is component, coordinate_system is localCylindrical'
    fields = (
        Field('specification', '/velocityInlet/velocity/specification', 'choice', 'Velocity Specification Method',
              leaf=False),
        Field('coordinate_system', '/velocityInlet/velocity/coordinateSystem', 'choice', 'Coordinate System',
              leaf=False, description='written with either specification'),
        Field('profile', '', 'choice', 'Profile Type', leaf=False,
              description='the profiles offered for the specification and coordinate system'),
    )
    fields += tuple(num(f'constant_{a}', LABELS[f'constant_{a}'], _cart(*VECTOR_PROFILES),
                        f'{cart_text}, profile is one of {list(VECTOR_PROFILES)}') for a in _XYZ)
    fields += (num('magnitude', 'Velocity Magnitude', _when(MAGNITUDE, None, (CONSTANT,)),
                   'specification is magnitudeNormal, profile is constant'),)
    fields += tuple(num(f'fluctuation_{a}', LABELS[f'fluctuation_{a}'], _cart(TURBULENT),
                        f'{cart_text}, profile is turbulentInlet', 'RMS fraction of the reference') for a in _XYZ)
    fields += (Field('mapped_interpolation_scheme', '', 'text', 'Interpolation Scheme', leaf=False,
                     when=_cart(MAPPED_INTERNAL), when_text=f'{cart_text}, profile is mappedInternalValue',
                     description='stored stripped; empty is cell'),)
    fields += tuple(num(f'mapped_offset_{a}', f'Sampling Offset {a.upper()}', _cart(MAPPED_INTERNAL),
                        f'{cart_text}, profile is mappedInternalValue', 'm') for a in _XYZ)
    fields += (Field('mapped_set_average', '', 'bool', 'Scale the sampled velocity to the average above', leaf=False,
                     when=_cart(MAPPED_VALUE), when_text=f'{cart_text}, profile is mappedValue'),)
    fields += tuple(num(n, LABELS[n], _cyl((CONSTANT,)), f'{cyl_text}, profile is constant')
                    for n in ('axial_velocity', 'radial_velocity', 'angular_speed'))
    fields += tuple(num(f'{p}_{a}', f'{LABELS[p]} {a.upper()}', _cyl(), cyl_text)
                    for p in ('axis_origin', 'axis_direction') for a in _XYZ)
    fields += tab('spatial_distribution', 'Spatial Distribution', _cart(SPATIAL),
                  f'{cart_text}, profile is spatialDistribution', '[x, y, z, Ux, Uy, Uz]')
    fields += tab('component_temporal', 'Temporal Distribution', _cart(TEMPORAL),
                  f'{cart_text}, profile is temporalDistribution', '[t, Ux, Uy, Uz]')
    fields += tab('magnitude_temporal', 'Temporal Distribution (magnitude)', _when(MAGNITUDE, None, (TEMPORAL,)),
                  'specification is magnitudeNormal, profile is temporalDistribution', '[t, Umag]')
    fields += tab('cylindrical_temporal', 'Temporal Distribution (local cylindrical)', _cyl((TEMPORAL,)),
                  f'{cyl_text}, profile is temporalDistribution', '[t, u, v, omega (rad/s)]')
    return [Table(key='velocityInlet', types=('velocityInlet', 'mapped'), what='the inlet velocity', fields=fields,
                  read=_read, check=_check, write=_write, choices=_choices)]


TABLES = _tables()


__all__ = ['COMPONENT', 'MAGNITUDE', 'CARTESIAN', 'CYLINDRICAL', 'PROFILES', 'CARTESIAN_ONLY', 'MAPPED_PATCH_ONLY',
           'EULER_PROFILES', 'VECTOR_PROFILES', 'LABELS', 'TABLES_OF', 'velocity_values', 'table_xml', 'steps',
           'scalars_steps', 'species_steps', 'interstitial_applies', 'is_euler', 'mapped_value_applies',
           'offered_profiles', 'case_of', 'TABLES']


def profile_refusal(profile, spec, coord, case: dict) -> str:
    """FF-0777: why ``profile`` is not offered for this specification / coordinate system / case,
    and what makes it accepted; '' when it is offered (or is no profile at all)."""
    if profile not in PROFILES or profile in offered_profiles(spec, coord, case):
        return ''
    cart = spec == COMPONENT and coord == CARTESIAN
    need_cart = ('Set Specification Method to Component and Coordinate System to Cartesian.'
                 if not cart else '')
    if case.get('euler') and profile not in EULER_PROFILES:
        return (f'Profile {profile!r} is not offered on multiphaseEuler: a phase inlet velocity is written '
                f'only as {", ".join(EULER_PROFILES)} (u.py _eulerInletU). Choose one of them.')
    if profile == INTERSTITIAL:
        return (f'Profile {profile!r} divides the velocity by a phase fraction, so it is '
                'offered only on a multiphaseEuler case or a dense-particle carrier, with a Cartesian '
                'component velocity. ' + need_cart).strip()
    if profile in MAPPED_PATCH_ONLY:
        return (f'Profile {profile!r} samples a neighbour patch, so it needs a boundary whose mesh patch is '
                f'`mapped` (mappedValueFvPatchField.C:150-160): set it in the Mapped dialog of such a patch, '
                f'with a Cartesian component velocity. ' + need_cart).strip()
    if profile in CARTESIAN_ONLY:
        return f'Profile {profile!r} is a Cartesian component profile. {need_cart}'
    return f'Profile {profile!r} is not offered here; offered: {list(offered_profiles(spec, coord, case))}'


class _OfferedProfiles(list):
    """The profile choices of the case; ``why(profile)`` names the reason one is not offered
    (read by fields._coerce, FF-0777)."""

    def __init__(self, items, case):
        super().__init__(items)
        self._case = case

    def why(self, profile) -> str:
        # a choice missing from the union is refused by the case, so the widest form says why
        return profile_refusal(profile, COMPONENT, CARTESIAN, self._case)
