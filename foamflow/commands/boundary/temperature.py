# -*- coding: utf-8 -*-
"""Group ``temperature`` of ``boundary.fields``: the boundary temperature group
(temperature_widget.py) its host dialogs embed, offered while the energy
model is on.

* ``profile`` -- the profiles the host offers (``PROFILES`` by type; the free
  stream offers constant, spatial and temporal);
* ``constant`` -- the temperature text, written as typed with the label
  "Temperature" (the store refuses a text that is no number);
* ``spatial_distribution`` -- rows [x, y, z, T] of a newly edited table (null
  keeps the stored one): at least three points, every T > 0;
* ``temporal_specification`` -- piecewiseLinear / polynomial;
  ``piecewise_linear`` rows [t, T] (null keeps the stored rows): every T > 0,
  t strictly increasing; ``polynomial`` -- the coefficients (null keeps the
  stored text): the first one > 0.

The refusal texts are the widget's. The steps are the widget's: the profile
(and the constant) noted, then for a distribution the profile again and the
edited table or polynomial (``BoundaryTemperature.applyToDB``).
"""
from __future__ import annotations

from typing import Optional

from . import _bsteps
from .fields import Field, Table

NS = 'https://foamflow.org'
CONSTANT, SPATIAL, TEMPORAL = 'constant', 'spatialDistribution', 'temporalDistribution'
OUTLET_MAPPED = 'outletMappedUniformInlet'
PIECEWISE, POLYNOMIAL = 'piecewiseLinear', 'polynomial'
# host type -> the profiles its dialog offers
PROFILES = {'freeStream': (CONSTANT, SPATIAL, TEMPORAL),
            'velocityInlet': (CONSTANT, SPATIAL, TEMPORAL, OUTLET_MAPPED),
            'mapped': (CONSTANT, SPATIAL, TEMPORAL, OUTLET_MAPPED)}
# host types whose dialog saves the group through the widget's data() (BoundaryTemperature.applyToDB)
DATA_HOSTS = ('velocityInlet', 'mapped')
MIN_POINTS = 3

TEXTS = {
    'edit_spatial': 'Edit Spatial Temperature Distribution.',
    'spatial_points': 'Spatial Temperature Distribution needs at least three non-colinear points: OpenFOAM '
                      'interpolates the table over the patch.',
    'spatial_positive': 'Every temperature in the spatial distribution must be a positive absolute temperature '
                        '(K). Edit the distribution.',
    'edit_piecewise': 'Edit Temperature Piecewise Linear Distribution.',
    'piecewise_positive': 'Every temperature in the piecewise linear distribution must be a positive absolute '
                          'temperature (K). Edit the distribution.',
    'piecewise_increasing': 'Row {0} of the piecewise linear distribution: the times must increase strictly. '
                            'Edit the distribution.',
    'edit_polynomial': 'Edit Temperature Polynomial Distribution.',
    'polynomial_positive': 'The polynomial temperature at t = 0 (its first coefficient) must be a positive '
                           'absolute temperature (K). Edit the polynomial.',
    'outlet_patch': 'Choose the outlet patch whose temperature the inlet takes.',
}


def _xpath(bxpath):
    return bxpath + '/temperature'


def stored_rows(db, txpath: str, rel: str, columns: int):
    """The stored table under ``rel`` as rows of floats; None when absent."""
    if not db.exists(f'{txpath}/{rel}'):
        return None
    from foamflow.base.base import SpatialScalarList, TemporalScalarList
    cls = SpatialScalarList if columns == 4 else TemporalScalarList
    return cls.fromElement(db.getElement(f'{txpath}/{rel}')).data()


def refusal(profile, spec=None, spatial=None, piecewise=None, polynomial=None, texts=None) -> Optional[tuple]:
    """The widget's checks of a distribution, in its order: ``(field, code,
    message)``. The tables / polynomial are the edited or else the stored
    ones (None: none stored)."""
    t = {**TEXTS, **(texts or {})}
    try:
        if profile == SPATIAL:
            if spatial is None:
                return 'spatial_distribution', 'missing', t['edit_spatial']
            if len(spatial) < MIN_POINTS:
                return 'spatial_distribution', 'out_of_range', t['spatial_points'], {'reason': 'too_few_points'}
            if not spatial or any(float(row[3]) <= 0 for row in spatial):
                return 'spatial_distribution', 'out_of_range', t['spatial_positive']
        elif profile == TEMPORAL and spec == PIECEWISE:
            if piecewise is None:
                return 'piecewise_linear', 'missing', t['edit_piecewise']
            if not piecewise or any(float(row[1]) <= 0 for row in piecewise):
                return 'piecewise_linear', 'out_of_range', t['piecewise_positive']
            for i in range(1, len(piecewise)):
                if float(piecewise[i][0]) <= float(piecewise[i - 1][0]):
                    return ('piecewise_linear', 'schema_refused', t['piecewise_increasing'].format(i + 1),
                            {'reason': 'not_ascending'})
        elif profile == TEMPORAL and spec == POLYNOMIAL:
            if not polynomial:
                return 'polynomial', 'missing', t['edit_polynomial']
            coefficients = str(polynomial).split()
            if not coefficients or float(coefficients[0]) <= 0:
                return 'polynomial', 'out_of_range', t['polynomial_positive']
    except (LookupError, ValueError, TypeError, AttributeError) as e:
        return 'profile', 'not_a_number', str(e)
    return None


def _cell(v) -> str:
    text = str(v)
    return text[:-2] if isinstance(v, float) and text.endswith('.0') else text


def _table_xml(tag, columns, rows) -> str:
    cols = ''.join(f'<{c}>{" ".join(_cell(r[i]) for r in rows)}</{c}>' for i, c in enumerate(columns))
    return f'<{tag} xmlns="{NS}">{cols}</{tag}>'


def steps(txpath: str, profile: str, constant=None, spec=None, spatial=None, piecewise=None, polynomial=None,
          labels: Optional[dict] = None) -> list:
    """The widget's writes: the profile (noted), the constant when constant;
    for a distribution the profile again and only the edited table /
    polynomial (None keeps the stored one)."""
    labels = {'profile': 'Temperature Profile', 'constant': 'Temperature', **(labels or {})}
    out = [_bsteps.setNoted(txpath + '/profile', profile, 'profile', labels['profile'])]
    if profile == CONSTANT:
        out.append(_bsteps.setNoted(txpath + '/constant', '' if constant is None else str(constant), 'constant',
                                    labels['constant']))
        return out
    out.append(_bsteps.setNoted(txpath + '/profile', profile, 'profile', None))
    if profile == SPATIAL and spatial is not None:
        out.append(_bsteps.place(txpath + '/spatialDistribution',
                                   _table_xml('spatialDistribution', 'xyzv', spatial), 'spatial_distribution'))
    elif profile == TEMPORAL:
        out.append(_bsteps.setNoted(txpath + '/temporalDistribution/specification', spec, 'temporal_specification',
                                    None))
        if spec == PIECEWISE and piecewise is not None:
            out.append(_bsteps.place(txpath + '/temporalDistribution/piecewiseLinear',
                                       _table_xml('piecewiseLinear', 'tv', piecewise), 'piecewise_linear'))
        elif spec == POLYNOMIAL and polynomial is not None:
            out.append(_bsteps.setNoted(txpath + '/temporalDistribution/polynomial', str(polynomial), 'polynomial',
                                        None))
    return out


def data_steps(db, txpath: str, profile: str, constant=None, spec=None, spatial=None, piecewise=None,
               polynomial=None, outlet_patch='', raw: bool = True) -> list:
    """``BoundaryTemperature.applyToDB`` (the hosts that save the widget's
    ``data()``): the profile, then the constant (stripped by the widget's
    PFloat) for constant and outlet-mapped, the outlet patch (created when
    missing), or the edited table / polynomial (None keeps the stored one).
    ``raw``: table cells as the window holds them (``str``), else a whole
    float without its ``.0``."""
    from .velocity_inlet import table_xml
    out = [_bsteps.setNoted(txpath + '/profile', profile, 'profile', None)]
    if profile in (CONSTANT, OUTLET_MAPPED):
        out.append(_bsteps.setNoted(txpath + '/constant', '' if constant is None else str(constant), 'constant', None))
    if profile == OUTLET_MAPPED:
        from xml.sax.saxutils import escape
        text = outlet_patch or ''
        if db.exists(txpath + '/outletPatch'):
            out.append(_bsteps.setNoted(txpath + '/outletPatch', text, 'outlet_patch', None))
        else:
            out.append(_bsteps.add(txpath, f'<outletPatch xmlns="{NS}">{escape(text)}</outletPatch>', 'outlet_patch'))
    elif profile == SPATIAL and spatial is not None:
        out.append(_bsteps.place(txpath + '/spatialDistribution',
                                 table_xml('spatialDistribution', 'xyzv', spatial, raw), 'spatial_distribution'))
    elif profile == TEMPORAL:
        out.append(_bsteps.setNoted(txpath + '/temporalDistribution/specification', spec, 'temporal_specification',
                                    None))
        if spec == PIECEWISE and piecewise is not None:
            out.append(_bsteps.place(txpath + '/temporalDistribution/piecewiseLinear',
                                     table_xml('piecewiseLinear', 'tv', piecewise, raw), 'piecewise_linear'))
        elif spec == POLYNOMIAL and polynomial is not None:
            out.append(_bsteps.setNoted(txpath + '/temporalDistribution/polynomial', str(polynomial), 'polynomial',
                                        None))
    return out


def constant_text(text, label: str = 'Temperature') -> str:
    """The widget's PFloat of the constant (stripped); ValueError with its text."""
    from ._params import pfloat as PFloat       # FF-0285: the one $name resolver
    return str(PFloat('' if text is None else str(text), label))


# ----------------------------------------------------------------- the table
def _offered(db, ctx):
    from foamflow.coredb.models_db import ModelsDB
    return None if ModelsDB.isEnergyModelOn(db) else 'the boundary temperature applies only with the energy model on'


def _read(db, ctx):
    tx = _xpath(ctx['xpath'])

    def leaf(rel):
        return db.getValue(f'{tx}/{rel}') if db.exists(f'{tx}/{rel}') else None
    return {'profile': leaf('profile'), 'constant': leaf('constant'),
            'spatial_distribution': None, 'spatial_distribution_stored': stored_rows(db, tx, 'spatialDistribution', 4),
            'temporal_specification': leaf('temporalDistribution/specification'),
            'piecewise_linear': None,
            'piecewise_linear_stored': stored_rows(db, tx, 'temporalDistribution/piecewiseLinear', 2),
            'polynomial': None, 'polynomial_stored': leaf('temporalDistribution/polynomial'),
            'outlet_patch': leaf('outletPatch') or ''}


def _check(values, env=None):
    profile, spec = values.get('profile'), values.get('temporal_specification')
    if env and env['ctx']['type'] in DATA_HOSTS and profile in (CONSTANT, OUTLET_MAPPED):
        try:
            constant_text(values.get('constant'))
        except ValueError as e:
            return 'constant', 'not_a_number', str(e)
        if profile == OUTLET_MAPPED and not values.get('outlet_patch'):
            return 'outlet_patch', 'missing', TEXTS['outlet_patch']

    def pick(name):
        return values.get(name) if values.get(name) is not None else values.get(name + '_stored')
    return refusal(profile, spec, pick('spatial_distribution'), pick('piecewise_linear'), pick('polynomial'))


def _write(db, ctx, values, labels, env):
    if ctx['type'] in DATA_HOSTS:
        constant = values.get('constant')
        if values['profile'] in (CONSTANT, OUTLET_MAPPED):
            constant = constant_text(constant)
        return data_steps(db, _xpath(ctx['xpath']), values['profile'], constant,
                          values.get('temporal_specification'), values.get('spatial_distribution'),
                          values.get('piecewise_linear'), values.get('polynomial'), values.get('outlet_patch'),
                          raw=False)
    return steps(_xpath(ctx['xpath']), values['profile'], values.get('constant'), values.get('temporal_specification'),
                 values.get('spatial_distribution'), values.get('piecewise_linear'), values.get('polynomial'), labels)


def _profile_is(*profiles):
    return lambda values, env=None: values.get('profile') in profiles


def _temporal(spec):
    return lambda values, env=None: values.get('profile') == TEMPORAL and values.get('temporal_specification') == spec


def outlet_patches(db, bcid) -> list:
    """The other boundaries of the region, by name (the widget's Outlet Patch list)."""
    from foamflow.coredb.boundary_db import BoundaryDB
    try:
        rname = BoundaryDB.getBoundaryRegion(str(bcid))
        return [name for b, name, _t in db.getBoundaryConditions(rname) if str(b) != str(bcid)]
    except LookupError:
        return []


def _choices(db, ctx):
    out = {'profile': list(PROFILES[ctx['type']])}
    if OUTLET_MAPPED in out['profile']:
        out['outlet_patch'] = outlet_patches(db, ctx['bcid'])
    return out


def _tables():
    fields = (
        Field('profile', '/temperature/profile', 'choice', 'Temperature Profile', leaf=False),
        Field('constant', '/temperature/constant', 'number', 'Temperature', leaf=False,
              when=_profile_is(CONSTANT, OUTLET_MAPPED), when_text='profile is constant or outletMappedUniformInlet',
              description='K; the free stream writes it as typed (the store refuses a non-number), the velocity '
                          'inlet stripped after its number check'),
        Field('outlet_patch', '', 'choice', 'Outlet Patch', leaf=False, when=_profile_is(OUTLET_MAPPED),
              when_text='profile is outletMappedUniformInlet (velocity inlet, Mapped)',
              description='the other boundary whose temperature the inlet takes'),
        Field('spatial_distribution', '', 'table', 'Spatial Distribution', leaf=False, when=_profile_is(SPATIAL),
              when_text='profile is spatialDistribution',
              description='rows [x, y, z, T]: a newly edited table (null keeps the stored one); at least three '
                          'points, every T > 0'),
        Field('spatial_distribution_stored', '', 'table', 'Spatial Distribution (stored)', leaf=False,
              read_only=True),
        Field('temporal_specification', '/temperature/temporalDistribution/specification', 'choice',
              'Temporal Distribution', choices=(PIECEWISE, POLYNOMIAL), leaf=False, when=_profile_is(TEMPORAL),
              when_text='profile is temporalDistribution'),
        Field('piecewise_linear', '', 'table', 'Piecewise Linear', leaf=False, when=_temporal(PIECEWISE),
              when_text='temporal_specification is piecewiseLinear',
              description='rows [t, T]: a newly edited table (null keeps the stored one); every T > 0, t strictly '
                          'increasing'),
        Field('piecewise_linear_stored', '', 'table', 'Piecewise Linear (stored)', leaf=False, read_only=True),
        Field('polynomial', '', 'text', 'Polynomial', leaf=False, when=_temporal(POLYNOMIAL),
              when_text='temporal_specification is polynomial',
              description='coefficients a0 a1 ... (null keeps the stored ones); a0 > 0'),
        Field('polynomial_stored', '', 'text', 'Polynomial (stored)', leaf=False, read_only=True),
    )
    return [Table(key='temperature', types=tuple(PROFILES), what='the boundary temperature', group='temperature',
                  fields=fields, offered=_offered, read=_read, check=_check, write=_write, choices=_choices)]


TABLES = _tables()


__all__ = ['CONSTANT', 'SPATIAL', 'TEMPORAL', 'OUTLET_MAPPED', 'PIECEWISE', 'POLYNOMIAL', 'PROFILES', 'DATA_HOSTS',
           'TEXTS', 'stored_rows', 'refusal', 'steps', 'data_steps', 'constant_text', 'outlet_patches', 'TABLES']
