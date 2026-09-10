# -*- coding: utf-8 -*-
from __future__ import annotations

from foamflow.openfoam.constant.momentum_transport import MomentumTransport


class TurbulenceProperties(MomentumTransport):
    """Wrapper class inheriting from MomentumTransport to preserve backward
    compatibility with old references.
    """
    pass
