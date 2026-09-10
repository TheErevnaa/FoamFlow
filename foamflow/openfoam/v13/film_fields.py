# -*- coding: utf-8 -*-

def get_required_film_fields(solver_module: str) -> list:
    """Return lists of required/optional fields for thin film solvers."""
    if solver_module == 'film':
        return ['delta', 'U', 'p', 'T']
    return ['delta', 'U', 'p']
