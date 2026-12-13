# -*- coding: utf-8 -*-
"""Group ``viscoelastic_stress`` of ``boundary.fields`` (GW.7 PF-17): the extra stress sigma at an inlet.

The Maxwell, Giesekus and PTT models solve a transport equation for sigma (a volSymmTensorField read
MUST_READ, Maxwell.C:143-153), so the stress the fluid carries in is a value of the inlet. The v13
tutorial incompressibleFluid/planarContraction states it: 0/sigma inlet fixedValue, zero. One optional
text leaf ``<inlet block>/viscoelasticStress`` holds the six components in the OpenFOAM order
(xx xy xz yy yz zz, m2/s2); absent is zero. Offered only where the region solves sigma.
"""
from __future__ import annotations

import math
from typing import Optional

from . import _bsteps
from .fields import Field, Table

NS = 'https://foamflow.org'
COMPONENTS = ('xx', 'xy', 'xz', 'yy', 'yz', 'zz')
RELATIVE = {'velocityInlet': '/velocityInlet', 'flowRateInlet': '/flowRateInlet'}
LEAF = 'viscoelasticStress'
NAMES = tuple(f'stress_{c}' for c in COMPONENTS)
LABELS = {f'stress_{c}': f'Stress {c.upper()}' for c in COMPONENTS}
NOT_OFFERED = ('no material of this region has a viscoelastic stress model; choose Maxwell, Giesekus or PTT as its '
               'Stress Model first')


def active(rname, db=None) -> bool:
    """The region solves sigma: a material (a film region: the film) with a viscoelastic stress model."""
    from foamflow.coredb.models_db import ModelsDB
    from foamflow.coredb.region_db import RegionDB
    from foamflow.coredb.stress_model_db import StressModelDB
    if ModelsDB.isFilmRegion(rname):
        from foamflow.openfoam.v13.film_laminar_models import VISCOELASTIC, stored_model
        return stored_model(db) in VISCOELASTIC
    mids = [RegionDB.getMaterial(rname), *RegionDB.getSecondaryMaterials(rname)]
    return any(StressModelDB.needsStressField(str(m)) for m in mids if m not in (None, '', '0', 0))


def stored(db, bxpath: str, bctype) -> list:
    """The six component texts of the inlet; zero where nothing is stored."""
    path = bxpath + RELATIVE[getattr(bctype, 'value', bctype)] + '/' + LEAF
    parts = (db.getValue(path) or '').split() if db.exists(path) else []
    return parts if len(parts) == 6 else ['0'] * 6


def refusal(values) -> Optional[tuple]:
    for name in NAMES:
        text = str(values.get(name) if values.get(name) is not None else '').strip()
        try:
            ok = math.isfinite(float(text or '0'))
        except ValueError:
            ok = False
        if not ok:
            return name, 'not_a_number', (f'{LABELS[name]}: {text!r} is not a number; enter a finite number (m2/s2), '
                                          'or leave it blank for 0.')
    return None


def steps(db, bxpath: str, bctype, values) -> list:
    """The leaf: created when a component is not zero, else left missing; set when it is there."""
    parent = bxpath + RELATIVE[getattr(bctype, 'value', bctype)]
    parts = [str(values.get(n) if values.get(n) is not None else '').strip() or '0' for n in NAMES]
    text = ' '.join(parts)
    if db.exists(f'{parent}/{LEAF}'):
        return [_bsteps.setNoted(f'{parent}/{LEAF}', text, LEAF, None)]
    if all(float(p) == 0 for p in parts):
        return []
    return [_bsteps.add(parent, f'<{LEAF} xmlns="{NS}">{text}</{LEAF}>', LEAF)]


def _read(db, ctx):
    return dict(zip(NAMES, stored(db, ctx['xpath'], ctx['type'])))


def _write(db, ctx, values, labels, env):
    return steps(db, ctx['xpath'], ctx['type'], values)


TABLES = [Table(key='viscoelastic_stress', group='viscoelastic_stress', types=tuple(RELATIVE),
                what='the viscoelastic stress at the inlet',
                offered=lambda db, ctx: None if active(ctx['region'], db) else NOT_OFFERED,
                read=_read, check=lambda values, env=None: refusal(values), write=_write,
                fields=tuple(Field(n, '', 'text', LABELS[n], leaf=False,
                                   description='m2/s2; blank is 0 (0/sigma fixedValue at the inlet)')
                             for n in NAMES))]


__all__ = ['COMPONENTS', 'RELATIVE', 'LEAF', 'NAMES', 'LABELS', 'NOT_OFFERED', 'active', 'stored', 'refusal', 'steps',
           'TABLES']
