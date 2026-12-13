# -*- coding: utf-8 -*-
"""Family ``reference``: the Reference Values page (stream S3, work package S3-5).

Six registered fields, written with ``fields.set``:

* ``reference.area | density | length | velocity | pressure`` -- the reference
  values of ``/referenceValues`` (force coefficients, the kinematic-pressure
  display); refused while the solver runs (a value already stored passes);
* ``reference.show_kinematic_pressure`` -- the project's display switch: on
  incompressible cases Results show p/rho as stored instead of Pa. An optional
  leaf, created on first write. Display only, so it is not refused while the
  solver runs.

``coverage.py`` says which control each route covers.
"""
from __future__ import annotations


def register(registry):
    from . import ops
    registry.add_fields(ops.fields())
