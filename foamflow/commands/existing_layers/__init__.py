# -*- coding: utf-8 -*-
"""Family ``existing_layers``: routes for operations the app's own layers
already have (the Setup options functions, the Results and Setup options
API methods, the workflow facade) that no other family claimed (P13).

Nothing here re-implements a layer's logic:

* ``setup_ops.py`` -- operations over the plain functions of
  ``foamflow.services.setup_api.materials`` / ``radiation`` / ``rules`` and
  over the Setup options API methods that take a ``BoundaryBinding``
  (a plain dict becomes the binding, then the method runs);
* ``results_ops.py`` -- the Results methods the adapters register in a form a
  plain caller cannot use (a job method the window calls in-process, a plane
  constructor that takes ``**inputs``);
* ``schemas.py`` -- schemas closing adapter operations registered ``open``;
* ``coverage.py`` -- which inventory rows each route covers
  (claims in ``coverage_p13.py``).
"""
from __future__ import annotations


def register(registry):
    from . import results_ops, setup_ops
    registry.add_operations(setup_ops.operations())
    registry.add_operations(results_ops.operations())
