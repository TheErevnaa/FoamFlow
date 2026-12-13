# -*- coding: utf-8 -*-
"""Fields of the family ``reference`` (written through ``fields.set``)."""
from __future__ import annotations

from .. import fields as F

FAMILY = 'reference'
XPATH = '/referenceValues'
SOURCE = 'foamflow.view.setup.reference_values.reference_values_page.ReferenceValuesPage.save'

# field id -> (leaf, English label, unit). The order is the page's order: a
# save that refuses several values shows the first one.
VALUES = (
    ('reference.area', 'area', 'Area', 'm2'),
    ('reference.density', 'density', 'Density', 'kg/m3'),
    ('reference.length', 'length', 'Length', 'm'),
    ('reference.velocity', 'velocity', 'Velocity', 'm/s'),
    ('reference.pressure', 'pressure', 'Pressure', 'Pa'),
)
SHOW_KINEMATIC = 'reference.show_kinematic_pressure'


def fields() -> list:
    out = [F.Field(fid, F.NUMBER, label, xpath=f'{XPATH}/{leaf}', unit=unit, refused_while_solver_runs=True,
                   source=SOURCE)
           for fid, leaf, label, unit in VALUES]
    out.append(F.Field(
        SHOW_KINEMATIC, F.BOOL, 'Show kinematic pressure', xpath=f'{XPATH}/showKinematicPressure',
        optional_leaf=(XPATH, 'showKinematicPressure'),
        applies_when='always; display only: on incompressible cases Results show p/rho (m2/s2) instead of Pa',
        source='foamflow.base.units.field_units.setShowKinematicPressure'))
    return out
