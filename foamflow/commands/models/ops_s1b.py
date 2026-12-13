# -*- coding: utf-8 -*-
"""Operations of sub-stream S1b (work package S1-6 parts C and D)."""


def operations():
    from . import dpm, film
    return [*dpm.operations(), *film.operations()]
